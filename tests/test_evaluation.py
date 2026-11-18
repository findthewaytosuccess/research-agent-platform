import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.evaluation import citation_check, evaluate, score_claims


class EvaluationTests(unittest.TestCase):
    def test_no_experiment_is_unresolved_not_correct_rejection(self):
        score = score_claims([], "mismatch")
        self.assertEqual(score["correct_reject_count"], 0)
        self.assertEqual(score["unresolved_count"], 1)
        score = score_claims([{"status": "mismatch", "verification_recomputed": False}], "mismatch")
        self.assertEqual(score["correct_reject_count"], 0)

    def test_acceptance_needs_expected_value_and_independent_verification(self):
        supported = [{"status": "supported", "verification_recomputed": True}]
        self.assertEqual(score_claims(supported, "supported")["correct_accept_count"], 1)
        self.assertEqual(score_claims(supported, "mismatch")["false_accept_count"], 1)
        self.assertEqual(score_claims(supported, None)["false_accept_count"], 1)
        unverified = [{"status": "supported", "verification_recomputed": False}]
        self.assertEqual(score_claims(unverified, "supported")["false_accept_count"], 1)
        rejected = [{"status": "mismatch", "verification_recomputed": True}]
        self.assertEqual(score_claims(rejected, "mismatch")["correct_reject_count"], 1)

    def test_citation_checks_text_and_original_source_map(self):
        with TemporaryDirectory() as temp:
            study = Path(temp)
            (study / "sources.json").write_text(json.dumps({
                "sources": [{"id": "S1"}],
                "line_map": [{"corpus_line": 1, "source_id": "S1", "label": "S1:L3"}],
            }), encoding="utf-8")
            (study / "corpus.txt").write_text("[S1:L3] measured 2.2\n", encoding="utf-8")
            plan = {"source_evidence": [{"excerpts": [{"line": 1, "text": "[S1:L3] measured 2.2"}]}]}
            self.assertTrue(citation_check(study, plan)["citations_locatable"])
            plan["source_evidence"][0]["excerpts"][0]["text"] = "[S1:L3] measured 9.9"
            self.assertFalse(citation_check(study, plan)["citations_locatable"])

    def test_comparison_keeps_paired_inputs_budgets_and_records_failure(self):
        with TemporaryDirectory() as temp:
            with patch("reproproof.evaluation.investigate", side_effect=ValueError("fixture failure")) as run:
                result = evaluate(Path(__file__).resolve().parents[1], Path(temp))
            self.assertEqual(run.call_count, 10)
            for index in range(0, 10, 2):
                fixed, adaptive = run.call_args_list[index:index + 2]
                self.assertEqual(fixed.args[:3], adaptive.args[:3])
                self.assertEqual(fixed.kwargs["cases"], adaptive.kwargs["cases"])
                self.assertEqual(fixed.kwargs["max_actions"], adaptive.kwargs["max_actions"])
                self.assertEqual(fixed.kwargs["max_experiments"], adaptive.kwargs["max_experiments"])
                self.assertEqual((fixed.kwargs["policy"], adaptive.kwargs["policy"]), ("fixed", "adaptive"))
            self.assertFalse(result["all_runs_completed"])
            self.assertTrue(Path(result["json"]).is_file())
            self.assertEqual(result["totals"]["adaptive"]["unresolved_count"], 5)
            self.assertEqual(result["totals"]["adaptive"]["correct_reject_count"], 0)


if __name__ == "__main__":
    unittest.main()
