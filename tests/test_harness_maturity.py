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

    def test_legacy_quota_records_only_dispatched_calls(self):
        from reproproof.analyst.model import BudgetError
        from reproproof.web import WorkbenchServer
        from reproproof.conversation_budget import Quota
        from reproproof.conversation_meter import bind, client


        def make(*args, **kwargs):
            def respond(messages):
                respond.calls.append({"usage": {"prompt_tokens": 8, "completion_tokens": 3}})
                return {"answer": "ok"}
            respond.calls = []
            return "fixture", respond

        with tempfile.TemporaryDirectory() as tmp:
            server = WorkbenchServer(Path(__file__).resolve().parents[1], Path(tmp), 0, auth_required=False)
            self.addCleanup(server.server_close)
            chat = server.chat_store.create("quota")["id"]
            mem = server.conversation.mem
            m = Meter("local", {})
            m.quota = Quota(mem, chat, "research-job", 1, 2000)
            with bind(m):
                _, run = client(make, "local", {"max_tokens": 200})
                run([])
                with self.assertRaises(BudgetError):
                    run([])
            self.assertEqual((len(m.calls), m.tokens, m.summary()["provider_tokens"]), (1, 11, 11))
            budget = mem.budget_view(chat, 1, 2000, 64000)
            self.assertEqual((budget["calls"], budget["accounted_tokens"], budget["provider_tokens"]), (1, 11, 11))

    def test_subtask_receipts_are_isolated_and_sum_to_parent_quota(self):
        from reproproof.analyst.model import subtask_owner
        from reproproof.conversation_budget import Quota
        from reproproof.web import WorkbenchServer

        with tempfile.TemporaryDirectory() as tmp:
            server = WorkbenchServer(Path(__file__).resolve().parents[1], Path(tmp), 0, auth_required=False)
            self.addCleanup(server.server_close)
            chat = server.chat_store.create("delegation")["id"]
            mem = server.conversation.mem
            quota = Quota(mem, chat, "job", 3, 500)
            for owner, usage in [(None, 25), ("read-a", 13), ("read-b", 18)]:
                token = subtask_owner.set(owner)
                try:
                    with quota.ticket(100, 15) as receipt:
                        receipt.update(sent=True, tokens=usage)
                finally:
                    subtask_owner.reset(token)
            with mem.db() as db:
                charges = dict(db.execute("SELECT owner,tokens FROM cm_charge WHERE chat=?", (chat,)))
                self.assertEqual(tuple(quota.totals(db)), (3, 56))
            self.assertEqual(charges, {"job": 25, "job/read-a": 13, "job/read-b": 18})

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

    def test_incomplete_provider_body_retries_only_the_model_request(self):
        import http.client
        import io
        import os
        from unittest.mock import MagicMock, patch
        from reproproof.planner import ModelCallError

        incomplete = MagicMock()
        incomplete.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"partial")
        success = json.dumps({"choices": [{"message": {"content": '{"ok":true}'}, "finish_reason":"stop"}],
                              "usage": {"total_tokens": 17}}).encode()
        with patch.dict(os.environ, {"LOCAL_MODEL_NAME": "local-fixture"}), patch("reproproof.planner.request.build_opener") as build:
            build.return_value.open.side_effect = [incomplete, io.BytesIO(success), incomplete, incomplete]
            meter = Meter("local", {})
            self.assertTrue(meter.call("explain", "Answer in JSON", {})["ok"])
            self.assertEqual([r["role"] for r in meter.calls], ["explain", "explain/transport-retry"])
            self.assertEqual(meter.summary()["provider_tokens"], 17)
            with self.assertRaises(ModelCallError):
                meter.call("next_action", "Decide", {})
            self.assertEqual(build.return_value.open.call_count, 4)

    def test_repack_under_remaining_quota_preserves_current_request(self):
        from unittest.mock import Mock

        sent = []
        def factory(*args, **kwargs):
            def respond(messages):
                sent.append(json.loads(messages[-1]["content"]))
                return {"reply": "ok"}
            respond.calls = [{"usage": {"total_tokens": 71}}]
            return "fixture", respond

        meter = Meter("local", {}, factory)
        meter.quota = Mock()
        meter.quota.available_tokens.return_value = 2400
        context = {"current": "Explain the collected evidence",
                   "history": [{"id": "old-msg", "text": "evidence " * 2000}]}
        meter.call("explain", "Use the current evidence", context, 600)
        assembly = meter.calls[0]["assembly"]
        self.assertEqual(assembly["window_bound"], meter.window)
        self.assertEqual(assembly["admission_bound"], 2400)
        self.assertLessEqual(assembly["input_bytes_bound"] + assembly["output_reserved"], 2400)
        self.assertEqual(sent[0]["current"], context["current"])
        self.assertEqual(sent[0]["history"][0]["id"], "old-msg")
        self.assertEqual(meter.tokens, 71)

    def test_reworded_evidence_gap_requires_a_new_observation_to_keep_retrying(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "values.csv"
            data.write_text("year,value\n1,10\n2,20\n", encoding="utf8")
            dataset = Catalog(root).dataset(data)
            meter = Meter("local", {})
            roles = []

            def reply(role, *args):
                roles.append(role)
                if role == "next_action":
                    if roles.count(role) == 1:
                        return {"action": "use", "id": "table.inspect"}
                    return {"action": "finish", "conclusion": "仅有两条观测"}
                if role == "bind_arguments":
                    return {"arguments": {"end": "first", "count": 2, "columns": ["value"]}}
                self.assertEqual(role, "verify_conclusion")
                return {"complete": False, "answer": "没有独立重复",
                        "gap": "missing independent sample " + str(len(roles))}

            meter.call = reply
            result = start_research(dict(question="这份观测是否足以支持推广？", mode="harness",
                corpus_mode="provided", model_profile="local", harness={"dataset": dataset}), root, meter=meter)
            self.assertEqual(roles.count("verify_conclusion"), 2)
            self.assertEqual(len(result["harness"]["actions"]), 1)
            self.assertEqual(result["status"], "partial")

    def test_table_revision_compares_duplicate_row_values_and_pins_both_versions(self):
        from reproproof.analyst.service import continue_research
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "values.csv"
            data.write_text("value\n1\n1\n2\n1\n", encoding="utf8")
            dataset = Catalog(root).dataset(data)
            first = start_research(dict(question="读取最初三行", mode="harness",
                model_profile="local", corpus_mode="provided", harness={"dataset": dataset}),
                root, meter=Meter("local", {}))
            second = continue_research(root, first["session_id"], "读取最后两行，再与上一版对照",
                                       meter=Meter("local", {}))
            answer = second["findings"]["answer"]
            self.assertIn("旧版选取 3 行，本版选取 2 行，其中 2 行取值相同", answer)
            self.assertIn(first["harness"]["actions"][0]["ref"], answer)
            self.assertIn(second["harness"]["actions"][0]["ref"], answer)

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

    def test_explicit_device_switch_updates_only_current_chat(self):
        from reproproof.web import WorkbenchServer
        from reproproof.conversation_commands import compute_resource_edit
        import uuid

        with tempfile.TemporaryDirectory() as tmp:
            server = WorkbenchServer(Path(__file__).resolve().parents[1], Path(tmp), 0, auth_required=False)
            self.addCleanup(server.server_close)
            def turn(chat, question, **kwargs):
                return server.conversation.turn(dict(chat_id=chat, request_id=uuid.uuid4().hex,
                    question=question, provider="offline", mode="agent", **kwargs))
            chats = [server.chat_store.create("devices")["id"] for _ in range(2)]
            for chat in chats:
                turn(chat, "资源只允许一张GPU", edit=[dict(op="add", quote="资源只允许一张GPU", kind="constraint")])
            mem = server.conversation.mem
            initial = mem.state(chats[0])
            self.assertIsNone(compute_resource_edit("如果改用CPU会怎样？", initial["items"]))
            turn(chats[0], "这项GPU研究现在改用CPU，暂不执行。")
            self.assertEqual([v["body"] for v in mem.state(chats[0])["items"]], ["改用CPU"])
            self.assertEqual(mem.state(chats[1])["items"][0]["body"], "资源只允许一张GPU")
            self.assertFalse(mem.tasks(chats[0]))
            with mem.db() as db:
                old = db.execute("SELECT ending FROM cm_item WHERE id=?", (initial["items"][0]["id"],)).fetchone()
            self.assertEqual(old[0], "superseded")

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
            for row in records:
                self.assertIn(row["ref"], result["findings"]["answer"])
            self.assertEqual(
                result["revision"],
                resume(root, sid, cp.parent.name, rid, Meter("local", {}), None)[
                    "revision"
                ],
            )
