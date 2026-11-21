"""Real localhost -> configured state graph -> SQLite RAG tests, without external requests.

Only the provider-forwarding test replaces the agent with an explicitly named
stub. Other jobs use the real offline intent, graph, index and report pipeline.
"""
import importlib.util
import json
import os
from pathlib import Path
from reproproof.graph_runtime import graph_backend
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from reproproof.web import WorkbenchServer


ROOT = Path(__file__).resolve().parents[1]


class WebAgentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.out = Path(self.temporary.name) / "runs"
        self.server = WorkbenchServer(ROOT, self.out, 0, auth_required=False)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_address[1])

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.temporary.cleanup()

    def request(self, path, body=None):
        request = Request(self.base + path,
                          data=None if body is None else json.dumps(body).encode("utf-8"),
                          headers={} if body is None else {"Content-Type": "application/json", "Origin": self.base})
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.read().decode("utf-8")
        except HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def payload(self):
        return {"question": "比较材料导热率的证据与尚缺的实验条件。",
                "sources": ["open_question/field_note.md", "open_question/review_note.md"],
                "cases": [], "max_actions": 16, "max_experiments": 2,
                "mode": "agent", "provider": "offline", "embedding": "lexical",
                "network": False, "paper_limit": 5}

    def submit(self, payload):
        code, response = self.request("/api/jobs", payload)
        self.assertEqual(code, 202, response)
        job_id = json.loads(response)["id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            code, response = self.request("/api/jobs/" + job_id)
            self.assertEqual(code, 200)
            job = json.loads(response)
            if job["status"] in {"completed", "failed"}:
                return job
            time.sleep(.02)
        self.fail("Agent HTTP job did not finish within 20 seconds")

    def test_real_agent_graph_indexes_and_serves_grounded_report_without_network(self):
        # Poison only network entry points: a mistaken external call must fail this test.
        with patch("reproproof.papers.discover_papers", side_effect=AssertionError("network=False must not discover")) as discover, \
                patch("reproproof.intent.live_client", side_effect=AssertionError("offline must not call a model")) as model:
            job = self.submit(self.payload())
        discover.assert_not_called()
        model.assert_not_called()
        self.assertEqual(job["status"], "completed", job)
        result = job["result"]
        self.assertEqual(result["provider"], "offline")
        self.assertEqual(result["graph"], graph_backend(Path(result["checkpoint"]))[-1])
        self.assertEqual(result["scientific_status"], "pending_verification")
        self.assertEqual(result["index"]["retrieval_mode"], "lexical_bm25")
        self.assertGreaterEqual(result["retrieved_chunks"], 1)
        self.assertTrue(Path(result["checkpoint"]).is_file())
        with closing(sqlite3.connect(result["database"])) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 2)
            self.assertGreater(db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 0)
        folder = Path(result["study_dir"])
        trace = json.loads((folder / "graph-trace.json").read_text(encoding="utf-8"))
        completed = [step["node"] for step in trace if step["status"] == "completed"]
        self.assertEqual(completed, ["classify_intent", "local_documents", "index_documents", "retrieve", "synthesize", "report"])
        hits = json.loads((folder / "retrieval.json").read_text(encoding="utf-8"))
        docs = {d["id"]: d for d in json.loads((folder / "documents.json").read_text(encoding="utf-8"))}
        for hit in hits:
            source = docs[hit["document_id"]]["text"]
            self.assertEqual(hit["text"], source[hit["char_start"]:hit["char_end"]])
        code, report = self.request(job["report_url"])
        self.assertEqual(code, 200)
        self.assertIn(result["graph"], report)
        self.assertIn("原文行", report)
        self.assertIn("未经模型归纳", report)
        for name in ("intent.json", "index.json", "retrieval.json", "synthesis.json", "graph-trace.json"):
            entry = next(a for a in job["artifacts"] if a["name"] == name)
            self.assertEqual(self.request(entry["url"])[0], 200)

    def test_explicit_provider_reaches_agent_and_unknown_options_are_rejected(self):
        """Explicit agent stub checks transport; no real DeepSeek call is made here."""
        def agent_transport_stub(question, out, **kwargs):
            self.assertEqual(kwargs["provider"], "deepseek")
            self.assertEqual(kwargs["embedding"], "lexical")
            self.assertFalse(kwargs["network"])
            self.assertEqual(kwargs["sources"], [ROOT / "examples/open_question/field_note.md", ROOT / "examples/open_question/review_note.md"])
            folder = out / "agent-transport-stub"
            folder.mkdir(parents=True)
            (folder / "research.md").write_text("明确标记：仅传参测试替身", encoding="utf-8")
            return {"study_dir": str(folder), "report": str(folder / "research.md"),
                    "status": "transport_stub", "provider": kwargs["provider"]}
        value = self.payload()
        value["provider"] = "deepseek"
        value["intent_provider"] = "jev"
        with patch("reproproof.agent.run_agent", side_effect=agent_transport_stub) as call:
            job = self.submit(value)
            self.assertEqual(job["status"], "completed", job)
            self.assertEqual(job["result"]["provider"], "deepseek")
            call.assert_called_once()
            self.assertEqual(call.call_args.kwargs["intent_provider"], "jev")
        for key, bad in [("unexpected", "ignored?"), ("provider", "fake"), ("mode", "unknown"),
                         ("embedding", "auto"), ("network", "false"), ("paper_limit", True), ("intent_provider", "unknown")]:
            with self.subTest(key=key):
                value = self.payload()
                value[key] = bad
                self.assertEqual(self.request("/api/jobs", value)[0], 400)

    def test_catalog_jobs_and_artifacts_never_return_environment_secrets(self):
        # Only synthetic sentinels are used; real process credentials are never inspected.
        sentinels = {"DEEPSEEK_API_KEY": "standard-test-secret-must-not-leak",
                     "DEEPSEEK_APIKEY": "alias-test-secret-must-not-leak",
                     "TYPESAFE_API_KEY": "typesafe-test-secret-must-not-leak"}
        with patch.dict(os.environ, sentinels):
            code, catalog = self.request("/api/catalog")
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(catalog)["deepseek_available"])
            self.assertTrue(json.loads(catalog)["jev_available"])
            job = self.submit(self.payload())
            self.assertEqual(job["status"], "completed", job)
            responses = [catalog, json.dumps(job, ensure_ascii=False)]
            responses += [self.request(a["url"])[1] for a in job["artifacts"]]
            for secret in sentinels.values():
                self.assertTrue(all(secret not in response for response in responses))
        self.assertFalse(any(a["name"].endswith(".sqlite") for a in job["artifacts"]))


if __name__ == "__main__":
    unittest.main()
