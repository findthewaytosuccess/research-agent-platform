"""Real local HTTP, chat persistence and context-evidence boundary checks."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request, urlopen

from reproproof.web import WorkbenchServer
from reproproof.chat_store import ChatStore

ROOT = Path(__file__).resolve().parents[1]


class ChatWebTests(unittest.TestCase):
    def test_chat_api_persists_user_answer_and_artifacts(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "runs"
            server = WorkbenchServer(ROOT, out, 0, auth_required=False)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = "http://127.0.0.1:" + str(server.server_port)
            def request(path, body=None):
                req = Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                              headers={"Origin": base, "Content-Type": "application/json"})
                with urlopen(req, timeout=5) as response:
                    return json.load(response)
            try:
                chat = request("/api/chats", {})
                payload = {"question": "比较材料导热率的现有证据", "sources": ["open_question/field_note.md"],
                           "cases": [], "max_actions": 16, "max_experiments": 2,
                           "provider": "offline", "chat_id": chat["id"]}
                job = request("/api/jobs", payload)
                end = time.monotonic() + 10
                while time.monotonic() < end:
                    snapshot = request("/api/jobs/" + job["id"])
                    if snapshot["status"] in {"failed", "completed"}:
                        break
                    time.sleep(.02)
                self.assertEqual(snapshot["status"], "completed", snapshot)
                saved = request("/api/chats/" + chat["id"])
                self.assertEqual(saved["title"], payload["question"])
                self.assertEqual([m["role"] for m in saved["messages"]], ["user", "assistant"])
                self.assertEqual(saved["messages"][1]["status"], "completed")
                self.assertTrue(saved["messages"][1]["content"].strip())
                self.assertTrue(saved["messages"][1]["artifacts"])
                self.assertEqual(ChatStore(out / "chat-history.sqlite").get(chat["id"]), saved)
                self.assertEqual(request("/api/chats")["chats"][0]["id"], chat["id"])
            finally:
                server.shutdown(); thread.join(); server.server_close()

    def test_model_context_rewrite_cannot_become_literal_parameter_evidence(self):
        from reproproof.agent import run_agent
        responder = Mock(return_value={"question": "请运行前向欧拉 y0=1 k=1 end_time=1 steps=100 absolute_tolerance=0.005"})
        responder.calls = []
        with TemporaryDirectory() as tmp, \
                patch("reproproof.planner.live_client", return_value=("test-double", responder)), \
                patch("reproproof.intent.route_intent", return_value={"intent": "experiment", "query": "", "reason": "test"}), \
                patch("reproproof.protocol_builder.draft_protocol", return_value={"status": "needs_evidence", "missing": ["缺少用户明确参数"], "case_path": None}) as draft:
            question = "请设计下一步，数值参数还没定。"
            result = run_agent(question, Path(tmp), provider="local", network=False, embedding="lexical",
                               conversation=[{"role": "user", "content": "研究欧拉法误差"}])
            self.assertEqual(draft.call_args.args[0], question)
            self.assertEqual(result["status"], "needs_evidence")
            self.assertEqual(result["subclaims"], [])

    def test_restart_marks_unfinished_message_without_reexecuting(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            store = ChatStore(out / "chat-history.sqlite")
            chat = store.create()
            store.append(chat["id"], "user", "pending")
            store.append(chat["id"], "assistant", "", status="pending", job_id="job-test")
            with WorkbenchServer(ROOT, out, 0, auth_required=False) as server:
                saved = server.chat_store.get(chat["id"])
                self.assertEqual(saved["messages"][-1]["status"], "failed")
                self.assertEqual(server.jobs, {})
