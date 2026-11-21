import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener

from reproproof.chat_stream import read_completion, visible_reply
from reproproof.planner import ModelCallError
from reproproof.web import WorkbenchServer


class StreamTests(unittest.TestCase):
    def test_visible_top_level_reply_only(self):
        self.assertEqual(visible_reply('{"changes":[{"reply":"internal"}],"reply":"later', True), "")
        self.assertEqual(visible_reply('{"action":"research","reply":"planning', True), "")
        self.assertEqual(visible_reply('{"reply":"late","action":"respond"', True), "late")
        self.assertEqual(visible_reply(r'{"action":"respond","reply":"hi\n\u4', True), "hi\n")
        self.assertEqual(visible_reply(r'{"action":"respond","reply":"hi\uD83D', True), "hi")
        self.assertEqual(visible_reply(r'{"action":"respond","reply":"hi\uD83D\uDE80', True), "hi🚀")
        self.assertEqual(visible_reply(r'{"reply":"quote: \"hello\"', False), 'quote: "hello"')

    def test_disconnected_reader_does_not_cancel_or_duplicate_committed_turn(self):
        from reproproof.chat_stream import reply_preview

        release = threading.Event()
        provider_calls = []

        def client_factory(*args, **kwargs):
            def respond(messages):
                provider_calls.append(messages)
                emit, _ = reply_preview.get()
                emit("delta", text="前半")
                if not release.wait(6):
                    raise TimeoutError("test did not release the provider")
                respond.calls.append({"usage": {"total_tokens": 17}})
                return {"action": "respond", "reply": "前半和后半", "changes": []}

            respond.calls = []
            return "fixture", respond

        with tempfile.TemporaryDirectory() as tmp, patch("reproproof.planner._live_client", client_factory):
            server = WorkbenchServer(Path(__file__).resolve().parents[1], Path(tmp), 0, auth_required=False)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                chat = server.chat_store.create()["id"]
                base = f"http://127.0.0.1:{server.server_port}"
                payload = dict(chat_id=chat, request_id=uuid.uuid4().hex, question="解释测量误差。",
                               provider="local", mode="agent", sources=[], cases=[], max_actions=2, max_experiments=1)
                body = json.dumps(payload).encode()
                headers = {"Origin": base, "Content-Type": "application/json"}
                client = build_opener(ProxyHandler({}))
                request = Request(base+"/api/turns", data=body, headers={**headers,"Accept":"application/x-ndjson"})
                with client.open(request, timeout=8) as stream:
                    while json.loads(stream.readline())["event"] != "delta":
                        pass
                # A live provider call must not occupy the ASGI event loop.
                with client.open(base+"/api/chats/"+chat, timeout=3) as response:
                    self.assertEqual(json.load(response)["messages"][-1]["content"], "")
                release.set()
                with client.open(Request(base+"/api/turns", data=body, headers=headers), timeout=8) as response:
                    self.assertEqual(json.load(response)["reply"], "前半和后半")
                self.assertEqual(len(provider_calls), 1)
                self.assertEqual(len(server.chat_store.get(chat)["messages"]), 2)
            finally:
                release.set()
                server.shutdown()
                worker.join(10)
                server.server_close()

    def test_incomplete_stream_is_not_a_completed_reply(self):
        chunk = json.dumps({"choices":[{"delta":{"content":'{"action":"respond","reply":"部分'}}]}).encode()
        events = []
        with self.assertRaises(ModelCallError) as failure:
            read_completion(io.BytesIO(b"data: "+chunk+b"\n\n"), lambda kind, **data: events.append(data), True, 10000)
        self.assertEqual(failure.exception.code, "transport")
        self.assertEqual(events, [{"text":"部分"}])

    def test_http_delivers_delta_before_provider_finishes_and_replay_is_idempotent(self):
        gate = threading.Event()
        requests = []

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()

                def send(delta, finish=None):
                    item = dict(model="fixture", choices=[dict(delta=delta, finish_reason=finish)])
                    self.wfile.write(("data: " + json.dumps(item) + "\n\n").encode())
                    self.wfile.flush()

                send({"reasoning_content":"hidden"})
                send({"content":'{"action":"respond","reply":"先到的'})
                gate.wait(10)
                send({"content":'正文","changes":[]}'}, "stop")
                self.wfile.write(b'data: {"choices":[],"usage":{"total_tokens":42}}\n\ndata: [DONE]\n\n')
                self.wfile.flush()

        provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        with tempfile.TemporaryDirectory() as tmp:
            app = WorkbenchServer(Path(__file__).resolve().parents[1], Path(tmp), 0, auth_required=False)
            for server in (provider, app):
                threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                chat = app.chat_store.create()["id"]
                base = "http://127.0.0.1:" + str(app.server_address[1])
                body = dict(chat_id=chat, request_id=uuid.uuid4().hex, provider="local", mode="agent",
                            question="解释测量误差。", sources=[], cases=[], max_actions=4, max_experiments=1)
                req = Request(base+"/api/turns", data=json.dumps(body).encode(),
                              headers={"Origin":base,"Content-Type":"application/json","Accept":"application/x-ndjson"})
                client = build_opener(ProxyHandler({}))
                with patch.dict(os.environ, LOCAL_MODEL_NAME="fixture", LOCAL_BASE_URL=f"http://127.0.0.1:{provider.server_port}/v1"):
                    with client.open(req, timeout=12) as response:
                        self.assertIn("ndjson", response.headers["Content-Type"])
                        self.assertEqual(json.loads(response.readline())["event"], "start")
                        accepted = json.loads(response.readline())
                        self.assertEqual(accepted["event"], "accepted")
                        self.assertEqual(json.loads(response.readline())["event"], "reset")
                        self.assertEqual(json.loads(response.readline()), {"event":"delta", "text":"先到的"})
                        self.assertEqual(app.chat_store.get(chat)["messages"][-1]["content"], "")
                        gate.set()
                        tail = [json.loads(line) for line in response]
                    with client.open(req, timeout=8) as replay:
                        repeated = [json.loads(line) for line in replay]
                self.assertEqual(tail[0], {"event":"delta", "text":"正文"})
                self.assertEqual(tail[-1]["receipt"]["reply"], "先到的正文")
                self.assertEqual(repeated[-1], tail[-1])
                self.assertTrue(requests[0]["stream"])
                self.assertEqual(len(requests), 1)
                messages = app.chat_store.get(chat)["messages"]
                self.assertEqual([m["content"] for m in messages], [body["question"],"先到的正文"])
                self.assertEqual(app.conversation.state(chat)["budget"]["provider_tokens"], 42)
            finally:
                gate.set()
                for server in (app, provider):
                    server.shutdown()
                    server.server_close()
