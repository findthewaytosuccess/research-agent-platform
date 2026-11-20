"""Regressions observed through the merged workbench and the formal evaluator."""
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener
import uuid

from reproproof.analyst.model import Meter
from reproproof.analyst.service import start_research
from reproproof.harness.catalog import Catalog
from reproproof.harness.recovery import resume
from reproproof.web import WorkbenchServer
from scripts import evaluate_conversation_memory as evaluator


class Interrupt(BaseException):
    pass


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_sparse_checkpoint_and_retry(self):
        data = self.root / "table.csv"
        data.write_text("x,y\n1,2\n3,4\n")
        dataset = Catalog(self.root).dataset(data)
        sid, rid = uuid.uuid4().hex, uuid.uuid4().hex
        meter = Meter("local", {})
        plans = iter([{"action": "search_catalog", "query": "table"},
                      {"action": "use", "id": "table.inspect"},
                      {"action": "use", "id": "table.inspect"}, {"action":"finish","conclusion":"两次读取"}])
        counts = iter([1, 2])

        def model(role, *args):
            if role == "next_action":
                return next(plans)
            if role == "bind_arguments":
                return {"arguments": {"count": next(counts), "end": "first", "columns": ["x"]}}
            return {"complete": True, "answer": "两次读取"}

        meter.call = model
        def interrupt(event):
            if event.get("action") == "use_capability":
                raise Interrupt()
        with self.assertRaises(Interrupt):
            start_research(dict(question="观察并核对数据", mode="harness", model_profile="local",
                                corpus_mode="provided", harness={"dataset": dataset},
                                conversation_state={"items": [], "state_version": 1, "request_id": rid}),
                           self.root, session_id=sid, meter=meter, progress=interrupt)
        cp = next((self.root / "deep-research" / sid).glob("*/harness-checkpoint.json"))
        saved = json.loads(cp.read_bytes())
        self.assertEqual((saved["next_step"], saved["records"][0]["step"]), (3, 2))
        with patch.object(meter, "call", side_effect=OSError("planner temporarily unavailable")):
            with self.assertRaisesRegex(OSError, "temporarily unavailable"):
                resume(self.root, sid, cp.parent.name, rid, meter, None)
        self.assertFalse((cp.parent / "research_summary.json").exists())
        result = resume(self.root, sid, cp.parent.name, rid, meter, None)
        self.assertEqual(result["status"], "completed", result["errors"])
        actions = result["harness"]["actions"]
        self.assertEqual([r["step"] for r in actions], [2, 3])
        self.assertEqual(actions[0]["ref"], saved["records"][0]["ref"])
        self.assertEqual(resume(self.root, sid, cp.parent.name, rid, meter, None)["session_ref"], result["session_ref"])

    def http(self):
        server = WorkbenchServer(Path(__file__).resolve().parents[1], self.root, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        chat = server.chat_store.create()["id"]
        url = f"http://127.0.0.1:{server.server_address[1]}"
        client = build_opener(ProxyHandler({}))

        def post(question, **extra):
            data = dict(question=question, provider="local", mode="agent", chat_id=chat,
                        request_id=uuid.uuid4().hex, sources=[], cases=[], max_actions=4, max_experiments=1)
            data.update(extra)
            request = Request(url + "/api/turns", data=json.dumps(data).encode(),
                              headers={"Origin":url,"Content-Type":"application/json"})
            with client.open(request, timeout=12) as response:
                return json.load(response)
        return server, chat, post

    def test_compound_status_and_pause_or_metric(self):
        server, chat, post = self.http()
        c = server.conversation
        post("主指标使用RMSE", edit=[dict(op="add",kind="decision",quote="主指标使用RMSE")])
        job, sid = uuid.uuid4().hex, uuid.uuid4().hex
        with c.mem.db(True) as db:
            db.execute("INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (job, chat, sid, 1, "running", "正在核验", None, "r", "a", '{"legacy":false}', 1))
        server.jobs[job] = {"dispatched":True}
        rid = uuid.uuid4().hex
        edit = post("当前进度如何？把主指标改为 MAE。", request_id=rid)
        self.assertEqual(c.mem.state(chat)["version"], 2, edit)
        self.assertIn("MAE", c.mem.state(chat)["items"][0]["body"])
        self.assertEqual(post("当前进度如何？把主指标改为 MAE。", request_id=rid), edit)
        self.assertIn("正在核验", edit["reply"])
        paused = post("先查看当前进度，再暂停这个任务。")
        self.assertIn("正在核验", paused["reply"])
        self.assertEqual(c.mem.tasks(chat)[0]["status"], "pause_requested")
        self.assertEqual(c.mem.tasks(chat)[0]["state_version"], 1)

    def long_input(self, history, window):
        server, chat, post = self.http()
        server.conversation.window = window
        if history:
            for i in range(16):
                server.chat_store.append(chat, "user" if i % 2 == 0 else "assistant", f"讨论{i}。" * 90)
        request = "。请解释测量误差。"
        background = " ".join(f"第{i}组样本的条件已经登记" for i in range(2200))
        message = background[:15000 - len(request)] + request
        calls = []
        def factory(provider, **kw):
            def respond(messages):
                calls.append(messages)
                respond.calls.append({"usage":{"total_tokens":42}})
                if "Summarize earlier dialogue" in messages[0]["content"]:
                    return {"decisions":[],"open":[],"notes":"先前讨论"}
                if "literal quotes" in messages[0]["content"]:
                    return {"quotes":["测量误差"] if "测量误差" in messages[-1]["content"] else []}
                return {"action":"respond","reply":"测量误差是测量值与参照值的差。","changes":[]}
            respond.calls = []
            return "fixture", respond
        with patch("reproproof.planner._live_client", factory):
            result = post(message)
        self.assertEqual(result["action"], "respond", result)
        self.assertLessEqual(len(calls), 7)
        self.assertIn("测量误差", calls[-1][-1]["content"])
        if window == 64000:
            self.assertFalse(any("literal quotes" in m[0]["content"] for m in calls))
        else:
            self.assertTrue(any("literal quotes" in m[0]["content"] for m in calls))
        self.assertTrue(any(r["content"]==message for r in server.chat_store.get(chat)["messages"]))
        if history:
            self.assertGreater(server.conversation.mem.summary(chat)["version"], 0)

    def test_fitting_long_message(self):
        self.long_input(False, 64000)

    def test_long_message_after_history(self):
        self.long_input(True, 64000)

    def test_segmented_message_keeps_final_call(self):
        self.long_input(True, 18000)

    def test_coordinator_cli_propagates_child_failure(self):
        import sys
        (self.root / "freeze.json").write_text(json.dumps({"scenarios": [{"id": "broken"}]}))
        process = subprocess.run([sys.executable, evaluator.__file__, "--out", str(self.root)],
                                 capture_output=True, text=True, timeout=60)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("broken: exit=1", process.stderr)

    def test_worker_failure_and_missing_artifact(self):
        (self.root / "freeze.json").write_text(json.dumps({"scenarios":[{"id":"failed"},{"id":"incomplete"}]}))
        with patch.object(evaluator.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 1), subprocess.CompletedProcess([], 0)]):
            self.assertEqual(evaluator.run(self.root, "B1", self.root, 1), 1)
