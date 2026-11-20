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
            app = WorkbenchServer(Path(__file__).resolve().parents[1], Path(tmp), 0)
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
