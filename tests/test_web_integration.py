"""Real offline research through HTTP; no mocks, model calls or external services."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from urllib.request import Request, urlopen

from reproproof.web import WorkbenchServer


ROOT = Path(__file__).resolve().parents[1]


class RealWebIntegrationTests(unittest.TestCase):
    def test_real_evidence_branches_and_budget_stop_over_http(self):
        with TemporaryDirectory() as temporary:
            out = Path(temporary) / "runs"
            with WorkbenchServer(ROOT, out, 0, auth_required=False) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = "http://127.0.0.1:" + str(server.server_address[1])

                def get(path):
                    with urlopen(base + path, timeout=5) as response:
                        self.assertEqual(response.status, 200)
                        return response.read().decode("utf-8")

                def submit(cases, max_actions=16):
                    body = {"question": "材料 A 三次导热率记录的平均数是多少？比较材料性能还缺哪些证据？",
                            "sources": ["open_question/field_note.md", "open_question/review_note.md"],
                            "cases": cases, "max_actions": max_actions, "max_experiments": 2}
                    request = Request(base + "/api/jobs", data=json.dumps(body).encode("utf-8"),
                                      headers={"Content-Type": "application/json", "Origin": base})
                    with urlopen(request, timeout=5) as response:
                        self.assertEqual(response.status, 202)
                        job_id = json.loads(response.read())["id"]
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        job = json.loads(get("/api/jobs/" + job_id))
                        if job["status"] in {"completed", "failed"}:
                            break
                        time.sleep(.02)
                    self.assertEqual(job["status"], "completed", job)
                    self.assertIn("已生成研究记录", job["message"])
                    self.assertNotIn("研究完成", job["message"])
                    self.assertEqual(job["result"]["status"], "pending_verification")
                    report = get(job["report_url"])
                    self.assertIn("停止原因", report)
                    trace_link = next(a["url"] for a in job["artifacts"] if a["name"] == "trace.json")
                    self.assertIn("state_before", get(trace_link))
                    return job, report

                try:
                    homepage = get("/")
                    self.assertIn('<textarea id="question"', homepage)
                    self.assertIn('href="/deep-research"', homepage)
                    catalog = json.loads(get("/api/catalog"))
                    self.assertIn({"path": "open_question/kalman_design.md"}, catalog["sources"])

                    with self.subTest(branch="ready_protocol_executes_and_replays"):
                        ready, report = submit(["table/mean.json"])
                        claim = ready["result"]["subclaims"][0]
                        self.assertEqual(claim["status"], "supported")
                        self.assertTrue(claim["verification_recomputed"])
                        self.assertEqual(claim["metrics"]["checked_value"], "2.2")
                        self.assertIn("S1:L", report)
                        self.assertIn("S2:L", report)
                        receipt_link = next(a["url"] for a in ready["artifacts"] if a["name"].endswith("/receipt.json"))
                        receipt = get(receipt_link)
                        self.assertIn("supported", receipt)
                        self.assertIn("table_summary", receipt)
                        self.assertIn("verification_sha256", receipt)

                    with self.subTest(branch="missing_protocol_reads_and_stops"):
                        missing, report = submit([])
                        self.assertEqual(missing["result"]["subclaims"], [])
                        self.assertIn("缺少实验协议", missing["result"]["stop_reason"])
                        self.assertIn("没有执行实验", report)
                        self.assertFalse(any(a["name"].endswith("/receipt.json") for a in missing["artifacts"]))
                        plan = json.loads((Path(missing["result"]["study_dir"]) / "plan.json").read_text(encoding="utf-8"))
                        self.assertTrue(plan["hypotheses"])
                        self.assertTrue(plan["experiments"])
                        self.assertIn("read_lines", [step["action"] for step in plan["trace"]])
                        self.assertNotIn("execute", [step["action"] for step in plan["trace"]])

                    with self.subTest(branch="budget_stop_is_not_scientific_completion"):
                        stopped, report = submit(["table/mean.json"], max_actions=1)
                        self.assertIn("预算", stopped["result"]["stop_reason"])
                        self.assertEqual(stopped["result"]["subclaims"], [])
                        self.assertIn("没有执行实验", report)
                finally:
                    server.shutdown()
                    thread.join()


if __name__ == "__main__":
    unittest.main()
