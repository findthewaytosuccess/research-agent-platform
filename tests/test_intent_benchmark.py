import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.intent_benchmark import CASES, benchmark_intents


class IntentBenchmarkTests(unittest.TestCase):
    def test_missing_credentials_skip_both_columns_without_network(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True), \
                patch("reproproof.intent_benchmark.route_intent") as route:
            result = benchmark_intents(Path(temp))
            route.assert_not_called()
            self.assertFalse(result["all_routes_measured"])
            for summary in result["summary"].values():
                self.assertEqual(summary["skipped_count"], 12)
                self.assertEqual(summary["attempted_count"], 0)
                self.assertIsNone(summary["accuracy"])
                self.assertIsNone(summary["latency_seconds"]["mean"])
            self.assertTrue(Path(result["report"]).is_file())
            self.assertIn("未测", Path(result["report"]).read_text(encoding="utf-8"))

    def test_pairing_uses_identical_questions_and_preserves_simulation_label(self):
        gold = {case["question"]: case["expected"] for case in CASES}
        calls = []
        def fake(question, *, provider, intent_provider):
            calls.append((question, provider, intent_provider))
            return {"intent": gold[question], "model": "test-double", "classification_mode": "test_double",
                    "classifier_provider": intent_provider, "route_seconds": .25,
                    "reason": "synthetic protocol response", "model_calls": []}
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"TYPESAFE_API_KEY": "jev-sentinel", "DEEPSEEK_APIKEY": "deepseek-sentinel"}, clear=True), \
                patch("reproproof.intent_benchmark.route_intent", side_effect=fake):
            result = benchmark_intents(Path(temp), repeats=2)
            self.assertEqual(len(calls), 48)
            for index in range(0, len(calls), 2):
                self.assertEqual(calls[index][:2], calls[index + 1][:2])
                self.assertEqual({calls[index][2], calls[index + 1][2]}, {"model", "jev"})
            for summary in result["summary"].values():
                self.assertEqual(summary["accuracy"], 1)
                self.assertEqual(summary["wrong_execution_count"], 0)
                self.assertEqual(summary["clarify_rate"], .25)
                self.assertEqual(summary["latency_seconds"]["p50"], .25)
            self.assertTrue(all(row["execution_label"] == "仅模拟" for row in result["runs"]))
            saved = Path(result["json"]).read_text(encoding="utf-8")
            self.assertNotIn("jev-sentinel", saved)
            self.assertNotIn("deepseek-sentinel", saved)

    def test_http_failure_is_unmeasured_not_zero_accuracy(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"JEV_API_KEY": "sentinel"}, clear=True), \
                patch("reproproof.intent_benchmark.route_intent", side_effect=ValueError("provider returned HTTP 503")):
            result = benchmark_intents(Path(temp), intent_providers=("jev",))
            summary = result["summary"]["jev"]
            self.assertEqual(summary["error_count"], 12)
            self.assertEqual(summary["measured_count"], 0)
            self.assertIsNone(summary["accuracy"])
            self.assertEqual(summary["coverage"], 0)

    def test_wrong_execution_count_does_not_confuse_true_experiments(self):
        fake = {"intent": "experiment", "classifier_provider": "offline", "route_seconds": .1, "model_calls": []}
        with TemporaryDirectory() as temp, patch.dict(os.environ, {}, clear=True), \
                patch("reproproof.intent_benchmark.route_intent", return_value=fake):
            result = benchmark_intents(Path(temp), provider="offline", intent_providers=("offline",))
            summary = result["summary"]["offline"]
            self.assertEqual(summary["correct_count"], 3)
            self.assertEqual(summary["wrong_execution_count"], 9)
            self.assertEqual(summary["clarify_rate"], 0)

    def test_invalid_repeats_and_router_lists_fail_before_writing(self):
        for kwargs in ({"repeats": True}, {"repeats": 0}, {"intent_providers": ()},
                       {"intent_providers": ("jev", "jev")}, {"intent_providers": ("unregistered",)}):
            with TemporaryDirectory() as temp, self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    benchmark_intents(Path(temp), **kwargs)
                self.assertEqual(list(Path(temp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
