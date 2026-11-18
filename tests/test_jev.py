"""Protocol doubles only: these tests do not call the real Jev service."""
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from reproproof.jev import CHOICES, classify_jev, validate_response
from reproproof.intent import route_intent, prepare_search_query
from reproproof.planner import PlanError


def payload(choice="literature_review", probability=0.91, confidence=0.88):
    probs = {c: (1 - probability) / (len(CHOICES) - 1) for c in CHOICES}
    probs[choice] = probability
    return {"model": "jev-test-double", "answers": {"intent": {"type": "choice", "choice": choice,
            "confidence": confidence, "probabilities": probs}}, "usage": {"input_tokens": 300, "output_tokens": 4}}


class JevTests(unittest.TestCase):
    def call(self, response, question="帮我调研聚合物导热文献"):
        opener = Mock()
        opener.open.return_value = io.BytesIO(json.dumps(response).encode("utf-8"))
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": "typesafe-sentinel", "DEEPSEEK_APIKEY": "deepseek-sentinel"}, clear=True):
            result = classify_jev(question, transport=opener)
        return result, opener.open.call_args.args[0]

    def test_official_typed_request_and_provider_secret_isolation(self):
        result, req = self.call(payload())
        body = json.loads(req.data)
        self.assertEqual(req.full_url, "https://api.typesafe.ai/v1/systemone")
        self.assertEqual(req.get_header("Authorization"), "Bearer typesafe-sentinel")
        self.assertEqual(body["questions"]["intent"]["type"], "choice")
        self.assertEqual(set(body["questions"]["intent"]["criteria"]), set(CHOICES))
        self.assertEqual(set(body["state"]), {"user_request"})
        self.assertNotIn("deepseek-sentinel", str(req.header_items()) + req.data.decode())
        self.assertNotIn("typesafe-sentinel", json.dumps(result))
        self.assertEqual(result["intent"], "literature_review")
        self.assertTrue(result["query_preparation_required"])

    def test_low_probability_or_confidence_abstains(self):
        for probability, confidence in [(0.4, 0.8), (0.9, 0.2)]:
            result, _ = self.call(payload(probability=probability, confidence=confidence))
            self.assertEqual(result["intent"], "clarify")
            self.assertFalse(result["query_preparation_required"])

    def test_malformed_distribution_choice_or_usage_rejected(self):
        for mutate in [lambda p: p["answers"]["intent"].update(choice="shell"),
                       lambda p: p["answers"]["intent"].update(confidence=True),
                       lambda p: p["answers"]["intent"]["probabilities"].update(experiment=float("nan")),
                       lambda p: p["answers"]["intent"]["probabilities"].update(experiment=0.9),
                       lambda p: p["usage"].update(input_tokens=-1)]:
            p = payload(); mutate(p)
            with self.assertRaises(PlanError):
                validate_response(p)

    def test_missing_jev_key_does_not_reuse_deepseek_or_make_request(self):
        with patch.dict(os.environ, {"DEEPSEEK_APIKEY": "deepseek-sentinel"}, clear=True), \
                patch("reproproof.jev.request.build_opener") as opener:
            with self.assertRaisesRegex(PlanError, "TYPESAFE_API_KEY"):
                route_intent("调研论文", "deepseek", "jev")
            opener.assert_not_called()

    def test_http_failure_is_explicit_and_no_silent_fallback(self):
        opener = Mock()
        opener.open.side_effect = HTTPError("https://api.typesafe.ai/v1/systemone", 401, "secret response", {}, None)
        with patch.dict(os.environ, {"JEV_API_KEY": "alias-sentinel"}, clear=True):
            with self.assertRaisesRegex(PlanError, "HTTP 401"):
                classify_jev("Compare evidence", transport=opener)

    def test_auto_preserves_local_offline_and_no_key_behavior(self):
        with patch.dict(os.environ, {"TYPESAFE_API_KEY": "test"}, clear=True), \
                patch("reproproof.jev.classify_jev") as jev, \
                patch("reproproof.intent.classify_intent", return_value={"intent": "clarify", "provider": "local"}) as model:
            route_intent("private question", "local", "auto")
            route_intent("offline question", "offline", "auto")
            jev.assert_not_called()
            self.assertEqual(model.call_count, 2)
        with patch.dict(os.environ, {}, clear=True):
            result = route_intent("帮我调研热传导文献", "offline", "auto")
            self.assertEqual(result["classification_mode"], "offline_rules")

    def test_query_preparation_is_separate_and_does_not_reclassify(self):
        intent, _ = self.call(payload())
        responder = Mock(return_value={"query": "polymer thermal conductivity"})
        responder.calls = []
        result = prepare_search_query("帮我调研聚合物导热文献", intent, "deepseek", respond=responder)
        self.assertEqual(result["intent"], "literature_review")
        self.assertEqual(result["query"], "polymer thermal conductivity")
        self.assertEqual(result["classifier_provider"], "jev")
        self.assertIn("query_preparation", result)
        responder.assert_called_once()

    def test_experiment_choice_does_not_require_generation_step(self):
        intent, _ = self.call(payload("experiment"), "执行已指定的ODE实验")
        with patch("reproproof.intent.live_client") as client:
            self.assertEqual(prepare_search_query("执行", intent, "deepseek"), intent)
            client.assert_not_called()

    def test_langgraph_uses_jev_then_query_generation_only_for_retrieval(self):
        from reproproof.agent import run_agent
        intent, _ = self.call(payload())
        prepared = {**intent, "query": "polymer conductivity", "query_preparation_required": False}
        with TemporaryDirectory() as temp, patch("reproproof.jev.classify_jev", return_value=intent), \
                patch("reproproof.intent.prepare_search_query", return_value=prepared) as query, \
                patch("reproproof.papers.discover_papers", return_value={"papers": [], "errors": [], "requests": 0}):
            run = run_agent("帮我调研聚合物导热", Path(temp), provider="offline", intent_provider="jev", embedding="lexical")
            trace = json.loads((Path(run["study_dir"]) / "graph-trace.json").read_text(encoding="utf-8"))
            self.assertIn("prepare_query", [t["node"] for t in trace])
            self.assertEqual(run["intent"]["classifier_provider"], "jev")
            self.assertEqual(run["status"], "needs_evidence")
            query.assert_called_once()
