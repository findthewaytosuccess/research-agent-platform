import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from reproproof import planner


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.doc = planner.Source("source.md", "实验材料\n测量了衰减速率。\n限制：缺少对照组。".encode())

    def test_offline_uses_observable_lines_but_does_not_claim_execution(self):
        result = planner.offline_plan(self.doc, "衰减速率")
        self.assertEqual(result["source_evidence"][0]["start"], 2)
        self.assertEqual(result["source_evidence"][0]["excerpts"][0]["text"], "测量了衰减速率。")
        self.assertEqual(result["scientific_status"], "pending_verification")
        self.assertIs(result["experiment_executed"], False)
        self.assertEqual(result["trace"][1]["policy"], "fixed_offline_template")

    def test_offline_with_no_hits_does_not_fabricate_evidence(self):
        result = planner.offline_plan(self.doc, "chlorophyll")
        self.assertEqual(result["source_evidence"], [])
        self.assertGreater(len(result["open_questions"]), 0)

    def test_source_read_is_bounded_and_line_number_is_stable(self):
        source = planner.Source("x.csv", ("\ufeff\r\n" + "x" * 1000).encode())
        row = source.read(2, 2)[0]
        self.assertEqual(row["line"], 2)
        self.assertTrue(row["truncated"])
        self.assertEqual(len(row["text"]), planner.MAX_EXCERPT)
        with self.assertRaises(planner.PlanError):
            source.read(0, 1)
        with self.assertRaises(planner.PlanError):
            source.read(True, 1)

    def test_live_tool_protocol_and_grounded_completion(self):
        replies = [
            {"action": "search_source", "arguments": {"query": "衰减速率"}},
            {"action": "read_lines", "arguments": {"start": 2, "end": 3}},
            {"action": "finish_plan", "arguments": {
                "steps": ["查找对照测量。"], "gaps": ["缺少对照。"],
                "citations": [{"start": 2, "end": 3}]}},
        ]
        respond = Mock(side_effect=replies)
        result = planner.plan_with_model(self.doc, "衰减速率", "local", "mock", respond)
        self.assertEqual(len(result["trace"]), 3)
        self.assertEqual(result["source_evidence"][0]["excerpts"][1]["line"], 3)
        self.assertEqual(result["model"], "mock")

    def test_model_cannot_cite_unseen_third_line(self):
        replies = [
            {"action": "read_lines", "arguments": {"start": 1, "end": 1}},
            {"action": "finish_plan", "arguments": {"steps": ["查数据"], "gaps": [],
                    "citations": [{"start": 1, "end": 3}]}},
        ]
        with self.assertRaisesRegex(planner.PlanError, "not returned"):
            planner.plan_with_model(self.doc, "?", "local", "mock", Mock(side_effect=replies))

    def test_no_unsupported_or_implicit_actions_or_invented_verdict(self):
        for first in [
            {"action": "open_web", "arguments": {"url": "example"}},
            {"action": "read_lines", "arguments": {"start": 1, "end": 2, "status": "verified"}},
            {"action": "finish_plan", "arguments": {"steps": ["done"], "gaps": [], "citations": []}},
        ]:
            with self.subTest(first=first), self.assertRaises(planner.PlanError):
                planner.plan_with_model(self.doc, "?", "local", "mock", Mock(return_value=first))
        response = Mock(return_value={"action": "read_lines", "arguments": {"start": 1, "end": 1}})
        with self.assertRaisesRegex(planner.PlanError, "budget"):
            planner.plan_with_model(self.doc, "?", "local", "mock", response)
        self.assertEqual(response.call_count, planner.MAX_ACTIONS)

    def test_local_provider_pins_loopback_and_drops_remote_secret(self):
        for base in ["https://research.invalid/v1", "https://key@localhost/v1",
                     "http://localhost:bad/v1", "http://127.0.0.1/v2", "file://localhost/v1"]:
            with self.subTest(base=base), self.assertRaises(planner.PlanError):
                planner.local_chat_url(base)
        self.assertEqual(planner.local_chat_url("http://[::1]:8080/v1/"),
                         "http://[::1]:8080/v1/chat/completions")
        fake = Mock()
        body = {"choices": [{"message": {"content": '{"action":"read_lines","arguments":{"start":1,"end":1}}'}}]}
        response = io.BytesIO(json.dumps(body).encode("utf-8"))
        fake.open.return_value = response
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-sentinel", "LOCAL_MODEL_NAME": "fake",
                                     "LOCAL_BASE_URL": "http://127.0.0.1:8000/v1"}, clear=True), \
                patch.object(planner.request, "build_opener", return_value=fake):
            _, respond = planner.live_client("local")
            self.assertEqual(respond([])["action"], "read_lines")
        req = fake.open.call_args.args[0]
        self.assertNotIn("test-sentinel", str(req.header_items()) + str(req.data))

    def test_live_requires_real_key_and_no_output_overwrite(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            p = Path(folder) / "s.txt"
            p.write_text("alpha", encoding="utf-8")
            with self.assertRaisesRegex(planner.PlanError, "DEEPSEEK_API_KEY"):
                planner.build_plan("alpha", p, provider="deepseek")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(planner.main(["--source", str(p), "--question", "test", "--out", str(p)]), 2)
            self.assertEqual(p.read_text(encoding="utf-8"), "alpha")

    def test_deepseek_accepts_existing_apikey_alias_and_prefers_standard_name(self):
        for environment, expected in [
            ({"DEEPSEEK_APIKEY": " alias-sentinel "}, "alias-sentinel"),
            ({"DEEPSEEK_API_KEY": "standard-sentinel", "DEEPSEEK_APIKEY": "alias-sentinel"}, "standard-sentinel"),
            ({"DEEPSEEK_API_KEY": " ", "DEEPSEEK_APIKEY": "alias-sentinel"}, "alias-sentinel"),
        ]:
            with self.subTest(names=list(environment)), patch.dict(os.environ, environment, clear=True):
                fake = Mock()
                response = {"model": "test-model", "usage": {"total_tokens": 12},
                            "choices": [{"message": {"content": '{"action":"read_lines","arguments":{"start":1,"end":1}}'}}]}
                fake.open.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
                with patch.object(planner.request, "build_opener", return_value=fake):
                    _, respond = planner.live_client("deepseek")
                    respond([])
                req = fake.open.call_args.args[0]
                self.assertEqual(req.get_header("Authorization"), "Bearer " + expected)
                self.assertNotIn(expected, req.data.decode("utf-8"))
                self.assertNotIn(expected, json.dumps(respond.calls))

    def test_local_never_sends_either_deepseek_key_name(self):
        fake = Mock()
        fake.open.return_value = io.BytesIO(b'{"choices":[{"message":{"content":"{}"}}]}')
        with patch.dict(os.environ, {"LOCAL_MODEL_NAME": "test-local", "DEEPSEEK_APIKEY": "alias-sentinel",
                                     "DEEPSEEK_API_KEY": "standard-sentinel"}, clear=True), \
                patch.object(planner.request, "build_opener", return_value=fake):
            _, respond = planner.live_client("local")
            respond([])
        self.assertIsNone(fake.open.call_args.args[0].get_header("Authorization"))


if __name__ == "__main__":
    unittest.main()
