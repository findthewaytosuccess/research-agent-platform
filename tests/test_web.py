"""Loopback HTTP integration checks; the research call in job tests is a stub."""
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from reproproof.web import WorkbenchServer


ROOT = Path(__file__).resolve().parents[1]


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.out = Path(self.temporary.name) / "runs"
        self.out.mkdir()
        self.server = WorkbenchServer(ROOT, self.out, 0, auth_required=False)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.server.server_address[1])

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.temporary.cleanup()

    def request(self, path, body=None, origin=None, content_type="application/json"):
        headers = {}
        if body is not None:
            headers["Content-Type"] = content_type
            headers["Origin"] = self.base if origin is None else origin
        request = Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                          headers=headers)
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, response.read().decode("utf-8")
        except HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    @staticmethod
    def arguments():
        return {"question": "材料 A 的平均导热率是多少？", "sources": ["open_question/field_note.md"],
                "cases": ["table/mean.json"], "max_actions": 16, "max_experiments": 2}

    def test_catalog_exposes_sources_and_only_protocol_json(self):
        code, body = self.request("/api/catalog")
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertIn({"path": "table/mean.json"}, data["cases"])
        self.assertNotIn({"path": "jssp/data/instance.json"}, data["cases"])
        self.assertIn({"path": "open_question/field_note.md"}, data["sources"])

    def test_served_home_javascript_preserves_escapes_and_parses(self):
        code, body = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn('/static/app.js', body)
        code, script = self.request("/static/app.js")
        self.assertEqual(code, 200)
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node is optional; newline regression was checked, JS syntax check requires Node")
        served_script = self.out / "served-app.js"
        served_script.write_text(script, encoding="utf-8")
        checked = subprocess.run([node, "--check", str(served_script)], encoding="utf-8",
                                 capture_output=True, timeout=10, check=False)
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_post_rejects_cross_origin_and_non_json(self):
        self.assertEqual(self.request("/api/jobs", self.arguments(), origin="https://outside.example")[0], 403)
        self.assertEqual(self.request("/api/jobs", self.arguments(), content_type="text/plain")[0], 415)
        self.assertEqual(self.server.jobs, {})

    def test_rejects_arbitrary_source_and_boolean_budget(self):
        value = self.arguments()
        value["sources"] = ["../../.env"]
        self.assertEqual(self.request("/api/jobs", value)[0], 400)
        value = self.arguments()
        value["max_actions"] = True
        self.assertEqual(self.request("/api/jobs", value)[0], 400)
        self.assertEqual(self.server.jobs, {})

    def test_artifact_paths_cannot_escape_or_expose_secret_files(self):
        (Path(self.temporary.name) / "report.md").write_text("outside", encoding="utf-8")
        (self.out / ".env").write_text("secret", encoding="utf-8")
        self.assertEqual(self.request("/artifacts/%2e%2e/report.md")[0], 404)
        self.assertEqual(self.request("/artifacts/.env")[0], 404)
        self.assertEqual(self.request("/artifacts/..%5creport.md")[0], 404)

    def test_job_stub_produces_report_and_escaped_evidence(self):
        def research_stub(question, sources, provider, out, **kwargs):
            self.assertEqual(provider, "offline")
            self.assertEqual(kwargs["policy"], "adaptive")
            self.assertEqual(sources, [ROOT / "examples/open_question/field_note.md"])
            self.assertEqual(kwargs["cases"], [ROOT / "examples/table/mean.json"])
            study = out / "study-test"
            study.mkdir()
            (study / "research.md").write_text("材料报告 <script>alert(1)</script>", encoding="utf-8")
            (study / "receipt.json").write_text('{}', encoding="utf-8")
            return {"study_dir": str(study), "report": str(study / "research.md"), "status": "pending_verification"}

        with patch("reproproof.research.investigate", side_effect=research_stub) as investigate:
            code, body = self.request("/api/jobs", self.arguments())
            self.assertEqual(code, 202)
            job_id = json.loads(body)["id"]
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                _, response = self.request("/api/jobs/" + job_id)
                job = json.loads(response)
                if job["status"] in {"completed", "failed"}:
                    break
                time.sleep(.01)
            self.assertEqual(job["status"], "completed", job)
            self.assertEqual(len(job["artifacts"]), 2)
            code, report = self.request(job["report_url"])
            self.assertEqual(code, 200)
            self.assertIn("材料报告", report)
            self.assertIn("&lt;script&gt;", report)
            self.assertNotIn("<script>alert", report)
            investigate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
