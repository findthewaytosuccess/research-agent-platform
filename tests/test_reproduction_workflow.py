"""Real planner/worker/replay with an explicitly labelled source-fetch fixture.

No test needs the runs directory or downloads a paper. Four short source anchors
come from the public paper; the companion note is our own scoped recipe text.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.reproduction import reproduce
from reproproof.reproduction_runner import run_recipe as actual_run, replay_recipe


ROOT = Path(__file__).resolve().parents[1]
QUESTION = "请复现 arxiv:1904.09237 中审核支持的一维周期凸反例，并保留原始轨迹。"


def public_paper(**overrides):
    note = (ROOT / "examples/reproduction/adam_counterexample.md").read_text(encoding="utf-8")
    text = ("[P3:L1] remove the debiasing step\n"
            "[P4:L1] minimum regret\n"
            "[P5:L2] Algorithm 2 AMSG RAD\n"
            "[P10:L1] assume that the initial point is\n"
            "[P23:L1] Explicit test-boundary fixture; not a substitute for the entire paper.\n" + note)
    return {"id": "fixture-public-paper", "title": "On the Convergence of Adam and Beyond",
            "arxiv_id": "1904.09237v1", "url": "https://arxiv.org/abs/1904.09237", "doi": "",
            "authors": ["Sashank J. Reddi", "Satyen Kale", "Sanjiv Kumar"], "year": 2018,
            "provider": "arxiv", "access_level": "fulltext", "public": True, "text": text,
            "content_sha256": hashlib.sha256(text.encode()).hexdigest(), "fixture": True, **overrides}


def resolver(paper):
    def fetch(reference, dest, network=True):
        dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
        saved = deepcopy(paper)
        saved["text_path"] = str(dest / "source.txt")
        (dest / "source.txt").write_text(saved["text"], encoding="utf-8")
        return saved
    return fetch


class ReproductionWorkflowTests(unittest.TestCase):
    def test_plan_precedes_real_execution_and_completed_resume_is_idempotent(self):
        observed = []
        def audit_run(recipe_id, out, parameters=None):
            study = Path(out).parent
            for name in ("plan.json", "plan.md", "plan.html", "reproduction-plan.json", "preflight.json"):
                self.assertTrue((study / name).is_file(), name)
            preflight = json.loads((study / "preflight.json").read_text(encoding="utf-8"))
            digest = hashlib.sha256((study / "reproduction-plan.json").read_bytes()).hexdigest()
            self.assertEqual(preflight["plan_sha256"], digest)
            plan = json.loads((study / "reproduction-plan.json").read_text(encoding="utf-8"))
            self.assertEqual(parameters, plan["parameters"])
            observed.append(recipe_id)
            return actual_run(recipe_id, out, parameters)
        with TemporaryDirectory() as temp, \
                patch("reproproof.paper_input.resolve_reference", side_effect=resolver(public_paper())) as fetch, \
                patch("reproproof.reproduction_runner.run_recipe", side_effect=audit_run):
            result = reproduce(QUESTION, Path(temp), paper_refs=["arxiv:1904.09237"])
            self.assertEqual(result["status"], "partial_reproduction")
            self.assertEqual(result["scientific_status"], "limited_subexperiment_supported")
            self.assertTrue(result["verification"]["verification_recomputed"])
            self.assertEqual(replay_recipe(result["execution"]["run_dir"])["status"], "supported")
            trace = json.loads(Path(result["trace"]).read_text(encoding="utf-8"))
            self.assertEqual([e["stage"] for e in trace if e["status"] == "completed"],
                             ["acquire", "make_plan", "check_environment", "execute", "verify", "report"])
            again = reproduce("", Path(temp), resume=result["study_dir"])
            self.assertEqual(again, result)
            self.assertEqual(observed, ["adam_counterexample"])
            fetch.assert_called_once()

    def test_unsupported_paper_gets_full_plan_without_execution(self):
        paper = public_paper(arxiv_id="2401.12345", url="https://arxiv.org/abs/2401.12345", title="Unsupported computer-science paper")
        with TemporaryDirectory() as temp, patch("reproproof.paper_input.resolve_reference", side_effect=resolver(paper)), \
                patch("reproproof.reproduction_runner.run_recipe") as run:
            result = reproduce("请复现新论文实验", Path(temp), paper_refs=["arxiv:2401.12345"])
            self.assertEqual(result["status"], "plan_only")
            self.assertEqual(result["plan"]["status"], "needs_evidence")
            self.assertEqual(len(result["plan"]["stages"]), 9)
            self.assertTrue(result["plan"]["experiment_matrix"])
            self.assertTrue(result["plan"]["missing"])
            self.assertIsNone(result["execution"])
            self.assertIn("实验矩阵", Path(result["plan_html"]).read_text(encoding="utf-8"))
            run.assert_not_called()

    def test_plan_only_keeps_ready_recipe_but_does_not_run(self):
        with TemporaryDirectory() as temp, patch("reproproof.paper_input.resolve_reference", side_effect=resolver(public_paper())), \
                patch("reproproof.reproduction_runner.run_recipe") as run:
            result = reproduce(QUESTION, Path(temp), paper_refs=["arxiv:1904.09237"], execute=False)
            self.assertEqual(result["status"], "plan_only")
            self.assertEqual(result["plan"]["status"], "ready")
            self.assertIn("仅制定计划", result["stop_reason"])
            run.assert_not_called()

    def test_explicit_plan_only_or_negated_execution_is_honored(self):
        questions = ["请复现arxiv:1904.09237，但不要运行，只给方案。",
                     "请制定arxiv:1904.09237复现方案，暂不执行。",
                     "Reproduce arxiv:1904.09237; plan only.",
                     "Reproduce arxiv:1904.09237, but do not execute the experiments.",
                     "Reproduce arxiv:1904.09237; don't run anything yet."]
        for question in questions:
            with self.subTest(question=question), TemporaryDirectory() as temp, \
                    patch("reproproof.paper_input.resolve_reference", side_effect=resolver(public_paper())), \
                    patch("reproproof.reproduction_runner.run_recipe") as run:
                result = reproduce(question, Path(temp), paper_refs=["arxiv:1904.09237"], execute=True)
                self.assertEqual(result["status"], "plan_only")
                self.assertEqual(result["plan"]["status"], "ready")
                run.assert_not_called()

    def test_continue_executes_frozen_plan_once_without_refetch_or_replan(self):
        with TemporaryDirectory() as temp, patch("reproproof.paper_input.resolve_reference", side_effect=resolver(public_paper())) as fetch:
            result = reproduce(QUESTION, Path(temp), paper_refs=["arxiv:1904.09237"], execute=False)
            study = Path(result["study_dir"])
            originals = {n: (study / n).read_bytes() for n in ("plan.json", "plan.md", "plan.html", "reproduction-plan.json", "reproduction-sources.json")}
            with patch("reproproof.reproduction_plan.make_plan", side_effect=AssertionError("frozen plan must not be regenerated")), \
                    patch("reproproof.reproduction_runner.run_recipe", wraps=actual_run) as run:
                continued = reproduce("", Path(temp), resume=study, continue_execution=True)
                self.assertEqual(continued["status"], "partial_reproduction")
                self.assertTrue(continued["verification"]["verification_recomputed"])
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.kwargs["parameters"], result["plan"]["parameters"])
                again = reproduce("", Path(temp), resume=study, continue_execution=True)
                self.assertEqual(again, continued)
                self.assertEqual(run.call_count, 1)
            fetch.assert_called_once()
            for name, original in originals.items():
                self.assertEqual((study / name).read_bytes(), original, name)
            self.assertTrue(list(study.glob("result-before-execution-*.json")))

    def test_continue_rejects_modified_plan_or_source_before_execution(self):
        for filename in ("reproduction-plan.json", "reproduction-sources.json"):
            with self.subTest(filename=filename), TemporaryDirectory() as temp, \
                    patch("reproproof.paper_input.resolve_reference", side_effect=resolver(public_paper())), \
                    patch("reproproof.reproduction_runner.run_recipe") as run:
                result = reproduce(QUESTION, Path(temp), paper_refs=["arxiv:1904.09237"], execute=False)
                study = Path(result["study_dir"])
                (study / filename).write_text('{}', encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "冻结"):
                    reproduce("", Path(temp), resume=study, continue_execution=True)
                run.assert_not_called()

    def test_matching_title_without_identifier_or_abstract_cannot_run(self):
        papers = [public_paper(arxiv_id="", url="", id="unidentified-paper"),
                  public_paper(access_level="abstract")]
        for paper in papers:
            with self.subTest(level=paper["access_level"]), TemporaryDirectory() as temp, \
                    patch("reproproof.paper_input.resolve_reference", side_effect=resolver(paper)), \
                    patch("reproproof.reproduction_runner.run_recipe") as run:
                result = reproduce(QUESTION, Path(temp), paper_refs=["arxiv:1904.09237"])
                self.assertEqual(result["plan"]["status"], "needs_evidence")
                self.assertEqual(result["status"], "plan_only")
                run.assert_not_called()

    def test_unsupported_request_has_no_implicit_paper_guess(self):
        with TemporaryDirectory() as temp, patch("reproproof.paper_input.resolve_reference") as fetch, \
                patch("reproproof.reproduction_runner.run_recipe") as run:
            result = reproduce("请复现这篇论文，但还没有提供论文", Path(temp), network=False)
            self.assertEqual(result["status"], "plan_only")
            self.assertEqual(result["paper_count"], 0)
            self.assertTrue(result["plan"]["missing"])
            fetch.assert_not_called(); run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
