"""Regressions observed through the merged workbench and the formal evaluator."""
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from urllib.request import ProxyHandler, Request, build_opener
import uuid

from reproproof.analyst.model import Meter
from reproproof.analyst.service import start_research
from reproproof.harness.catalog import Catalog
from reproproof.harness.recovery import resume
from reproproof.web import Workbench, WorkbenchServer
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
        server = WorkbenchServer(Path(__file__).resolve().parents[1], self.root, 0, auth_required=False)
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

    def running_research(self):
        server, chat, post = self.http()
        first = post("仅使用CPU，主指标使用RMSE", edit=[
            dict(op="add", kind="constraint", quote="仅使用CPU"),
            dict(op="add", kind="decision", quote="主指标使用RMSE"),
        ])
        self.assertEqual(first["state_version"], 1)
        started, release = threading.Event(), threading.Event()

        def study(request, base, session_id, progress, meter):
            started.set()
            while not release.wait(0.02):
                meter.boundary()
            return dict(revision="rev-000000000001", status="completed",
                        findings={"answer": "完成"}, report=str(Path(base) / "report.md"))

        mock = patch("reproproof.analyst.service.start_research", side_effect=study)
        mock.start()
        self.addCleanup(mock.stop)
        job = server.conversation.turn(dict(chat_id=chat, request_id=uuid.uuid4().hex,
            question="开始研究", provider="local",
            _explicit_study={"mode":"harness", "materials":[], "corpus_mode":"provided"}))["job_id"]

        def stop():
            post("取消", command="cancel", target=job)
            release.set()
            self.wait_task(server.conversation, chat, {"cancelled", "completed"})
        self.addCleanup(stop)
        self.assertTrue(started.wait(5))
        return server.conversation, chat, post, first

    def wait_task(self, conversation, chat, statuses):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            task = conversation.mem.tasks(chat)[0]
            if task["status"] in statuses:
                return task
            time.sleep(0.02)
        self.fail(f"Expected task state in {statuses}, got {task}")

    def test_controls_for_waiting_and_inflight_jobs_have_durable_receipts(self):
        c, chat, post, _ = self.running_research()
        active = c.mem.tasks(chat)[0]["id"]
        waiting = c.turn(dict(chat_id=chat, request_id=uuid.uuid4().hex,
                              question="另做一个研究", provider="local",
                              _explicit_study={"mode":"harness", "materials":[], "corpus_mode":"provided"}))["job_id"]
        pause = post("暂停这个排队任务", command="pause", target=waiting)
        self.assertEqual((pause["current_status"], pause["control_applied"]), ("paused", True))
        self.assertEqual(c.server.job_snapshot(waiting)["status"], "paused")
        resume = post("恢复排队", command="resume", target=waiting)
        self.assertEqual(resume["current_status"], "queued")
        self.assertFalse(c.server.job_snapshot(waiting).get("dispatched"))
        rid = uuid.uuid4().hex
        stop = post("取消排队任务", command="cancel", target=waiting, request_id=rid)
        self.assertEqual((stop["current_status"], stop["control_applied"]), ("cancelled", True))
        self.assertEqual(post("取消排队任务", command="cancel", target=waiting, request_id=rid), stop)
        self.assertEqual(c.mem.run_progress(chat, active)["status"], "running")
        self.assertEqual(c.server.job_snapshot(waiting)["status"], "cancelled")

        post("暂停正在执行的任务", command="pause", target=active)
        self.wait_task(c, chat, {"paused"})
        self.assertEqual(c.server.job_snapshot(active)["status"], "paused")
        post("取消正在执行的任务", command="cancel", target=active)
        self.wait_task(c, chat, {"cancelled"})
        messages = {m["job_id"]: m for m in c.server.chat_store.get(chat)["messages"] if m.get("job_id")}
        restarted = SimpleNamespace(lock=threading.Lock(), jobs={}, conversation=c)
        for job in (waiting, active):
            self.assertEqual(messages[job]["status"], "cancelled")
            self.assertIn("取消", messages[job]["content"])
            statuses = [e["payload"]["status"] for e in c.mem.events(chat, job) if e["kind"] == "control.confirmed"]
            self.assertEqual(statuses, ["paused", "cancelled"])
            self.assertEqual(Workbench.job_snapshot(restarted, job)["status"], "cancelled")

    def test_constraints_then_edit_http(self):
        c, chat, post, _ = self.running_research()
        q = "请列出当前有效的约束，再把主指标改为 MAE。"
        rid = uuid.uuid4().hex
        result = post(q, request_id=rid, provider="offline")
        self.assertEqual(c.mem.state(chat)["version"], 2, result)
        self.assertEqual({v["body"] for v in c.mem.state(chat)["items"]}, {"仅使用CPU", "把主指标改为 MAE"})
        self.assertEqual({v["body"] for v in c.mem.state(chat, 1)["items"]}, {"仅使用CPU", "主指标使用RMSE"})
        for text in ("仅使用CPU", "RMSE", "MAE"):
            self.assertIn(text, result["reply"])
        self.assertEqual(result, post(q, request_id=rid, provider="offline"))
        self.assertEqual(c.mem.state(chat)["version"], 2)
        task = self.wait_task(c, chat, {"running"})
        self.assertEqual(task["state_version"], 1)

    def test_status_constraints_pause_http(self):
        c, chat, post, _ = self.running_research()
        q = "先查当前进度，列出当前有效约束，最后暂停这个任务。"
        rid = uuid.uuid4().hex
        result = post(q, request_id=rid, provider="offline")
        self.assertEqual(result.get("task_status"), "pause_requested", result)
        self.assertEqual(self.wait_task(c, chat, {"paused"})["state_version"], 1)
        self.assertIn("正在执行", result["reply"])
        self.assertIn("仅使用CPU", result["reply"])
        self.assertIn("RMSE", result["reply"])
        self.assertIn("暂停", result["reply"])
        self.assertEqual(result, post(q, request_id=rid, provider="offline"))
        self.assertEqual(c.mem.state(chat)["version"], 1)
        self.assertEqual({v["body"] for v in c.mem.state(chat)["items"]}, {"仅使用CPU", "主指标使用RMSE"})

    def test_unresolved_lookup_reports_pending_action(self):
        c, chat, post, _ = self.running_research()
        result = post("查阅上一版第1步观察，再取消这个任务。", provider="offline")
        self.assertEqual(result["action"], "clarify")
        self.assertIn("取消这个任务", result["pending_request"])
        self.assertIn(result["pending_request"], result["reply"])
        self.assertEqual(self.wait_task(c, chat, {"running"})["state_version"], 1)

    def test_recall_then_edit_http(self):
        c, chat, post, first = self.running_research()
        result = post("查回最初记录仅使用CPU时的原话，然后把主指标改为MAE。", provider="offline")
        self.assertIn(first["user_id"], result["reply"])
        self.assertEqual(c.mem.state(chat)["version"], 2, result)

    def test_previous_observation_then_edit_http(self):
        server, chat, post = self.http()
        source = self.root / "observations.csv"
        source.write_text("x,y\n1,2\n3,4\n", encoding="utf8")
        dataset = Catalog(self.root).dataset(source)
        post("主指标使用RMSE", edit=[dict(op="add", kind="decision", quote="主指标使用RMSE")])
        for question in ("读取最初一行", "继续原研究，读取最后一行并生成新版本"):
            job = post(question, dataset=dataset)
            self.assertIn("job_id", job, job)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                task = next(row for row in server.conversation.mem.tasks(chat) if row["id"] == job["job_id"])
                if task["status"] == "completed":
                    break
                time.sleep(.02)
            self.assertEqual(task["status"], "completed")
        before = server.conversation.mem.tasks(chat)
        result = post("查阅上一版第1步观察，不要重新运行，然后把主指标改为MAE。", provider="offline")
        self.assertIn(before[0]["revision"], result["reply"])
        self.assertEqual(server.conversation.mem.state(chat)["version"], 2, result)
        self.assertEqual(server.conversation.mem.tasks(chat), before)
        evidence = result["query_results"][0]["result"]["evidence"]
        self.assertEqual(evidence["value"]["selected"], [{"x":"1","y":"2"}])
        self.assertIn(evidence["artifact_ref"], result["reply"])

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
