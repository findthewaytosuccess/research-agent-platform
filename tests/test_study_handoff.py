"""Nested studies run against real registries and the retrieval runtime; only model replies are controlled."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.analyst import service
from reproproof.analyst.model import Meter
from reproproof.harness.recovery import resume
from reproproof.research_runtime.store import Registry
from test_research_analyst import Synthetic


class Interrupt(BaseException):
    pass


class StudyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        materials = []
        for i, rule in enumerate(("mean per query", "mean per collection", "best over repeats")):
            path = self.root / f"method-{i}.txt"
            path.write_text(
                f"Methods: sample precision uses the metric {rule}. Budgets differ.", encoding="utf8"
            )
            materials.append(str(path))
        dataset = self.root / "dataset"
        dataset.mkdir()
        docs = [
            dict(id=str(i), title=f"retrieval method {i}", text="fixed candidates for text search")
            for i in range(4)
        ]
        for name, obj in [
            ("corpus", docs),
            ("queries", [dict(id="q", question="document search method")]),
            ("qrels", {"q": ["2"]}),
        ]:
            (dataset / (name + ".json")).write_text(json.dumps(obj))
        self.request = dict(
            mode="harness",
            model_profile="local",
            materials=materials,
            question="Compare three papers and design a falsifiable retrieval experiment.",
            corpus_mode="provided",
            pilot_dataset=str(dataset),
            harness={"tools": ["research.study"]},
            conversation_state={"items": [], "state_version": 1, "request_id": "f" * 32},
        )
        self.contexts = []
        self.designs = []

    def meter(self, steps):
        meter = Meter("local", {})
        plans = iter(steps)

        def respond(role, prompt, ctx, maximum):
            if role == "next_action":
                self.contexts.append(ctx)
                tool = next(plans, "finish")
                return (
                    {"action": "finish", "conclusion": "Report the scoped result"}
                    if tool == "finish"
                    else {"action": "use", "id": tool}
                )
            if role == "bind_arguments":
                return {
                    "arguments": {"object": "feedback"}
                    if ctx["literature_study"]["feedback"]
                    else {"object": "hypotheses", "id": "H1"}
                }
            if role == "verify_conclusion":
                self.contexts.append(ctx)
                return {
                    "complete": True,
                    "answer": "Reviewed the primary evidence and recorded observations.",
                }
            if role == "design_experiment":
                self.designs.append(ctx["hypothesis"]["id"])
                return dict(
                    research_question="Does reranking help?",
                    controls="same candidates",
                    primary_metric="nDCG@10",
                    missing=[],
                    tool="retrieval_ablation.v1",
                )
            if role in {"expand", "rerank"}:
                meter.calls.append(dict(role=role, usage={}, seconds=0))
                return {"queries": ["retrieval method"]} if role == "expand" else {"promote": ["2", "0"]}
            if role == "critique":
                return {"retained": ctx["candidates"][:2], "decisions": []}
            answer = Synthetic.call(meter, role, prompt, ctx, maximum)
            if role == "coordinator":
                answer["pilot_relevant"] = True
            return answer

        meter.call = respond
        return meter

    def test_three_papers_select_second_test_and_continue(self):
        initial = service.start_research(
            self.request, self.root, meter=self.meter(["research.study", "study.read"])
        )
        self.assertEqual(initial["status"], "completed", initial["errors"])
        self.assertEqual(len(initial["papers"]), 3)
        self.assertEqual(len(self.contexts[-1]["quotes"]), 3)
        self.assertEqual(initial["comparison"][0]["relation"], "different_conditions")
        study = initial["study"]
        self.assertEqual(study["state_version"], 1)
        self.assertEqual(len(study["retained"]), 2)
        self.assertEqual(self.designs, ["H0"])
        folder = Path(initial["report"]).parent
        reg = Registry(folder.parent / "registry", "analyst-" + initial["session_id"])
        with reg.db() as db:
            action_ref = initial["harness"]["actions"][0]["ref"]
            observation = json.loads(reg.read(db, action_ref))
            self.assertEqual(observation["study"]["revision"], study["revision"])
            self.assertIn(
                study["artifacts"]["papers.json"]["parent_ref"],
                reg.record(db, action_ref)["declared_dependencies"],
            )
            for card in initial["papers"].values():
                fact = card["facts"]["metric_definition"]
                source = reg.read(db, fact["artifact_ref"]).decode()
                self.assertEqual(source[fact["start"] : fact["end"]], fact["quote"])
                self.assertIn(
                    study["origin_ref"], reg.record(db, fact["artifact_ref"])["declared_dependencies"]
                )
        sid = initial["session_id"]
        second = service.continue_research(self.root, sid, "继续验证第二个假设", meter=self.meter([]))
        self.assertEqual(second["status"], "completed", second["harness"]["actions"])
        self.assertEqual(self.designs, ["H0", "H1"])
        feedback = second["study_feedback"][0]
        self.assertEqual(feedback["study_key"], study["retained"][1])
        with reg.db() as db:
            protocol = json.loads(reg.read(db, feedback["protocol_ref"]))
            scored = json.loads(reg.read(db, feedback["metrics_ref"]))
        self.assertEqual(protocol["hypothesis_id"], "H1")
        self.assertEqual(scored["rows"][0]["methods"]["V2"]["mrr10"], 1)
        from reproproof.harness.study import read_object

        pinned, deps = read_object(second, {"object": "protocol", "id": feedback["study_key"]}, reg)
        self.assertEqual(pinned["value"]["hypothesis_id"], "H1")
        self.assertEqual(deps, [feedback["protocol_ref"]])
        self.assertIn(feedback["metrics_ref"], Path(second["report"]).read_text(encoding="utf8"))
        self.assertNotIn("pilot_update", initial["hypotheses"]["retained"][1])
        third = service.continue_research(
            self.root, sid, "解释上轮实验的范围", meter=self.meter(["study.read"])
        )
        self.assertEqual(third["status"], "completed")
        event = third["harness"]["actions"][0]
        with reg.db() as db:
            recovered = json.loads(reg.read(db, event["ref"]))["value"][0]
        self.assertEqual(recovered["macro"], scored["macro"])
        self.assertEqual(recovered["study_key"], feedback["study_key"])
        self.assertEqual(third["study_feedback"], [feedback])
        self.assertIn(feedback["metrics_ref"], Path(third["report"]).read_text(encoding="utf8"))
        self.assertIsNone(third["pilot"])

    def test_changed_conditions_require_review_and_reject_foreign_selection(self):
        first = service.start_research(self.request, self.root, meter=self.meter(["research.study"]))
        sid = first["session_id"]
        with self.assertRaisesRegex(ValueError, "pinned revision"):
            service.continue_research(
                self.root, sid, "验证", selected="another-session/rev-wrong/H1", meter=self.meter([])
            )
        with self.assertRaisesRegex(ValueError, "does not exist"):
            service.continue_research(self.root, sid, "继续验证第三个假设", meter=self.meter([]))
        changed = {"state_version": 2, "items": [{"kind": "constraint", "body": "不允许模型重排"}]}
        meter = self.meter([])
        original = meter.call

        def model(role, prompt, ctx, cap):
            if role == "design_experiment":
                self.assertEqual(ctx["active_conditions"], changed["items"])
                return dict(
                    research_question="新条件下的检索",
                    controls="相同文档",
                    primary_metric="recall",
                    tool=None,
                    missing=["需要纯词法对照"],
                )
            return original(role, prompt, ctx, cap)

        meter.call = model
        revised = service.continue_research(
            self.root, sid, "继续验证第一个假设", conversation_state=changed, meter=meter
        )
        self.assertEqual(revised["status"], "partial")
        self.assertIsNone(revised["pilot"])
        self.assertEqual(revised["protocol"]["execution_readiness"], "requires_implementation")
        self.assertEqual(revised["study_feedback"], [])
        self.assertEqual(first["protocol"]["execution_readiness"], "ready")

    def test_unaccepted_import_does_not_publish_hypotheses(self):
        register = Registry.register

        def reject_observation(registry, path, *args, **kwargs):
            if path.name == "observation.json" and "study" in json.loads(path.read_bytes()):
                raise ValueError("could not accept transferred observation")
            return register(registry, path, *args, **kwargs)

        with patch.object(Registry, "register", reject_observation):
            state = service.start_research(self.request, self.root, meter=self.meter(["research.study"]))
        self.assertEqual(state["status"], "partial")
        self.assertEqual(state["papers"], {})
        self.assertNotIn("study", state)
        self.assertEqual(state["harness"]["actions"][0]["status"], "failed")

    def test_chat_ordinal_continues_bound_session(self):
        from contextlib import contextmanager
        import time
        import uuid
        from reproproof.web import WorkbenchServer
        from reproproof.conversation_binding import bind

        first = service.start_research(self.request, self.root, meter=self.meter(["research.study"]))
        server = WorkbenchServer(Path(__file__).resolve().parents[1], self.root, 0, auth_required=False)
        self.addCleanup(server.server_close)
        chat, _ = bind(server.conversation, first["session_id"], None)

        @contextmanager
        def fixture_meter(*args, **kwargs):
            yield self.meter([])

        with patch.object(server.conversation, "meter", fixture_meter):
            response = server.conversation.turn(
                dict(
                    chat_id=chat,
                    request_id=uuid.uuid4().hex,
                    question="继续验证第二个假设",
                    provider="local",
                    mode="agent",
                )
            )
            self.assertEqual(response["research_session_id"], first["session_id"])
            for _ in range(600):
                latest = server.conversation.mem.tasks(chat)[-1]
                if latest["status"] not in {"queued", "running"}:
                    break
                time.sleep(0.05)
        self.assertEqual(latest["status"], "completed", latest["progress"])
        published = service.get_research(self.root, first["session_id"])
        self.assertEqual(published["parent"], first["revision"])
        self.assertEqual(published["study_feedback"][-1]["study_key"], first["study"]["retained"][1])

    def test_resume_after_nested_publication_preserves_origin(self):
        sid = "a" * 32

        def stop(event):
            if event["action"] == "use_capability":
                raise Interrupt()

        with self.assertRaises(Interrupt):
            service.start_research(
                self.request,
                self.root,
                session_id=sid,
                meter=self.meter(["research.study"]),
                progress=stop,
            )
        cp = next((self.root / "deep-research" / sid).glob("*/harness-checkpoint.json"))
        before = json.loads(cp.read_bytes())["state"]["study"]
        restored = resume(self.root, sid, cp.parent.name, "f" * 32, self.meter(["finish"]), None)
        self.assertEqual(before, restored["study"])
        self.assertEqual(len(self.contexts[-1]["quotes"]), 3)
        self.assertEqual(self.designs, ["H0"])
