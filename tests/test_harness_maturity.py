"""Acceptance boundaries for context packing, durable observations and model accounting."""

import json
import tempfile
import unittest
from pathlib import Path
from reproproof.analyst.model import Meter
from reproproof.analyst.service import start_research
from reproproof.harness.catalog import Catalog
from reproproof.context_assembler import ContextAssembler
from reproproof.harness.recovery import resume


class SimulatedExit(BaseException):
    pass


class MaturityTests(unittest.TestCase):
    def test_missing_usage_is_estimated_from_observed_io(self):
        def factory(*args, **kwargs):
            def response(messages):
                return {"reply": "hello"}

            response.calls = [{}]
            return "fixture", response

        m = Meter("local", {}, factory)
        m.call("answer", "test", {}, 3000)
        row = m.calls[0]
        self.assertEqual(row["accounting_basis"], "estimated_bytes")
        self.assertGreater(m.tokens, row["input_bytes_bound"])
        self.assertLess(m.tokens, row["input_bytes_bound"] + 100)
        self.assertEqual(m.summary()["provider_tokens"], 0)

    def test_provider_window_failure_reassembles_once(self):
        from reproproof.planner import ModelCallError

        sizes = []

        def factory(*a, **kw):
            def reply(messages):
                sizes.append(len(json.dumps(messages)))
                if len(sizes) == 1:
                    raise ModelCallError("too large", "context_overflow")
                return {"ok": True}

            reply.calls = [{"usage": {"total_tokens": 42}}]
            return "test", reply

        m = Meter("local", {}, factory)
        self.assertEqual(
            m.call(
                "plan",
                "test",
                {"observations": [{"ref": "a@1", "summary": "x" * 3000}]},
            ),
            {"ok": True},
        )
        self.assertLess(sizes[1], sizes[0])
        self.assertEqual(len(m.calls), 2)
        self.assertEqual(m.summary()["provider_tokens"], 84)

    def test_window_and_cumulative_budget_are_independent(self):
        # A larger cumulative allowance does not admit a single oversized envelope.
        m = Meter("local", {"total_tokens": 256000})
        m.window = 128000
        with self.assertRaises(ValueError):
            m.call("test", "test", {"current": "a" * 140000})
        self.assertFalse(m.calls)
        m = Meter("local", {"total_tokens": 128000})
        m.window = 256000
        from reproproof.analyst.model import BudgetError

        with self.assertRaises(BudgetError):
            m.call("test", "test", {"current": "a" * 140000})
        self.assertFalse(m.calls)

    def test_rejected_admission_does_not_bill_a_completion(self):
        from reproproof.analyst.model import BudgetError

        def factory(*args, **kwargs):
            def denied(messages):
                raise BudgetError("shared budget busy")

            denied.calls = []
            return "fixture", denied

        m = Meter("local", {}, factory)
        with self.assertRaises(BudgetError):
            m.call("plan", "test", {}, 2000)
        self.assertEqual(
            (m.summary()["model_calls"], m.tokens, m.summary()["denied_requests"]),
            (0, 0, 1),
        )

    def test_context_pressure_keeps_state_and_full_source_pointer(self):
        state = {"version": 8, "items": [{"body": "主指标改为 MAE"}]}
        recorded = {
            "current": "核对结果",
            "active": state,
            "observations": [{"step": 1, "ref": "artifact@1", "summary": "X" * 8000}],
        }
        msgs, info = ContextAssembler().assemble("research", recorded, 1600, 250)
        pack = json.loads(msgs[-1]["content"])
        self.assertEqual(pack["active"], state)
        self.assertEqual(pack["observations"][0]["ref"], "artifact@1")
        self.assertLess(info["input_bytes_bound"] + 250, 1601)
        self.assertTrue(info["omitted"])
        self.assertEqual(len(recorded["observations"][0]["summary"]), 8000)

    def test_recover_original_revision_after_tool_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "series.csv"
            f.write_text("x,y\n1,4\n2,5\n3,6\n")
            key = Catalog(root).dataset(f)
            sid = "e" * 32
            rid = "f" * 32
            req = dict(
                question="逐次读取登记表的第1至第3个前缀",
                mode="harness",
                corpus_mode="provided",
                model_profile="local",
                harness={"dataset": key},
                conversation_state={"request_id": rid, "items": [], "state_version": 1},
            )

            def interrupt(event):
                raise SimulatedExit()

            with self.assertRaises(SimulatedExit):
                start_research(
                    req,
                    root,
                    session_id=sid,
                    meter=Meter("local", {}),
                    progress=interrupt,
                )
            cp = next(
                (root / "deep-research" / sid).glob("rev-*/harness-checkpoint.json")
            )
            first = json.loads(cp.read_bytes())["records"][0]["ref"]
            result = resume(root, sid, cp.parent.name, rid, Meter("local", {}), None)
            self.assertEqual(result["status"], "completed")
            records = result["harness"]["actions"]
            self.assertEqual([r["step"] for r in records], [1, 2, 3])
            self.assertEqual(records[0]["ref"], first)
            self.assertEqual(
                result["revision"],
                resume(root, sid, cp.parent.name, rid, Meter("local", {}), None)[
                    "revision"
                ],
            )
