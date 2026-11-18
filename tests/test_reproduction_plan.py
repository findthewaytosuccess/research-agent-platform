"""Plan provenance and readiness tests; model replies are explicit test doubles."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from reproproof.reproduction_plan import FACTS, make_plan, locate_quote
from reproproof.planner import PlanError


TEXT = ("[P1:L1] A controlled optimizer comparison.\n"
        "[P1:L2] The baseline method uses a fixed input sequence.\n"
        "[P2:L1] The experiment compares average regret on the same domain.\n"
        "[P2:L2] Missing training data must not be fabricated.\n")


def paper(**values):
    return {"id": "P1", "title": "A controlled optimizer comparison", "arxiv_id": "1904.09237v1",
            "url": "https://arxiv.org/abs/1904.09237", "provider": "arxiv", "access_level": "fulltext", "text": TEXT, **values}


def recipe(**values):
    return {"id": "registered-example", "paper_ids": ["arxiv:1904.09237"], "title": "A controlled optimizer comparison",
            "scope": "仅复核一个有限步数实例，不是完整论文。", "reproduction_level": "partial",
            "parameters": {"steps": 30}, "parameter_sources": {"steps": "本项目设计选择"},
            "source_refs": [{"quote": "baseline method uses a fixed input sequence"},
                            {"quote": "compares average regret on the same domain"}],
            "budget": {"cpu_only": True, "wall_timeout_seconds": 60}, **values}


def response(recommended=None):
    return {"facts": {key: None for key in FACTS}, "recommended_recipe": recommended,
            "missing": [], "experiments": []}


class ReproductionPlanTests(unittest.TestCase):
    def test_stable_citation_ids_fill_exact_pdf_quotes_without_model_copying(self):
        def answer(messages):
            data = json.loads(messages[1]["content"])
            citation = next(c for c in data["citation_candidates"] if "average regret" in c["quote"])
            result = response("registered-example")
            result["facts"]["metrics"] = {"value": "比较平均遗憾", "evidence": [
                {"paper_id": citation["paper_id"], "citation_id": citation["citation_id"]}]}
            return result
        responder = Mock(side_effect=answer); responder.calls = [{"model": "mock", "usage": {"total_tokens": 12}}]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = make_plan("复现", [paper()], root / "a", "local", respond=responder, recipes=[recipe()])
            self.assertEqual(plan["status"], "ready")
            self.assertEqual(plan["model_attempt_count"], 1)
            ev = plan["facts"]["metrics"]["evidence"][0]
            self.assertEqual(TEXT[ev["char_start"]:ev["char_end"]], ev["quote"])
            self.assertTrue(ev["citation_id"].startswith("C"))
            audit = json.loads(Path(plan["plan_attempts_path"]).read_text(encoding="utf-8"))
            self.assertEqual(audit["attempts"][0]["validation"], "passed")
            self.assertEqual(audit["model_calls"][0]["usage"]["total_tokens"], 12)
            second = make_plan("复现", [paper()], root / "b", recipes=[recipe()])
            self.assertEqual(json.loads(Path(plan["citation_candidates_path"]).read_text(encoding="utf-8")),
                             json.loads(Path(second["citation_candidates_path"]).read_text(encoding="utf-8")))

    def test_unknown_or_cross_paper_candidate_id_never_passes(self):
        for mode in ("unknown", "cross-paper"):
            def answer(messages):
                candidate = json.loads(messages[1]["content"])["citation_candidates"][0]
                result = response()
                result["facts"]["method"] = {"value": "算法", "evidence": [{
                    "paper_id": "P2" if mode == "cross-paper" else candidate["paper_id"],
                    "citation_id": candidate["citation_id"] if mode == "cross-paper" else "made-up-id"}]}
                return result
            responder = Mock(side_effect=answer); responder.calls = []
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                plan = make_plan("复现", [paper(), paper(id="P2", text="A different paper has a different experimental protocol.")],
                                 Path(tmp), "local", respond=responder)
                self.assertEqual(plan["status"], "needs_evidence")
                self.assertEqual(responder.call_count, 2)
                self.assertIsNone(plan["facts"]["method"]["value"])
                self.assertIn("different paper", plan["errors"][0])

    def test_one_feedback_repair_is_audited_and_does_not_relax_grounding(self):
        def answer(messages):
            result = response("registered-example")
            if len(messages) == 2:
                ev = {"paper_id": "P1", "quote": "invented equation and nonexistent hyperparameters"}
            else:
                candidate = json.loads(messages[1]["content"])["citation_candidates"][0]
                ev = {"paper_id": candidate["paper_id"], "citation_id": candidate["citation_id"]}
            result["facts"]["method"] = {"value": "受限方法", "evidence": [ev]}
            return result
        responder = Mock(side_effect=answer); responder.calls = []
        with TemporaryDirectory() as tmp:
            plan = make_plan("复现", [paper()], Path(tmp), "local", respond=responder, recipes=[recipe()])
            self.assertEqual(plan["status"], "ready")
            self.assertEqual(responder.call_count, 2)
            audit = json.loads(Path(plan["plan_attempts_path"]).read_text(encoding="utf-8"))
            self.assertIn("does not occur", audit["attempts"][0]["validation"])
            self.assertEqual(audit["attempts"][1]["validation"], "passed")
            self.assertEqual(plan["errors"], [])
            self.assertNotIn("invented equation", plan["facts"]["method"]["evidence"][0]["quote"])

    def test_known_recipe_needs_fulltext_identity_and_actual_anchors(self):
        with TemporaryDirectory() as tmp:
            plan = make_plan("复现这篇论文中可在CPU运行的实例", [paper()], Path(tmp), recipes=[recipe()])
            self.assertEqual(plan["status"], "ready")
            self.assertEqual(plan["recipe_id"], "registered-example")
            self.assertEqual(plan["reproduction_level"], "partial")
            self.assertFalse(plan["experiment_executed"])
            self.assertEqual(plan["parameters"], {"steps": 30})
            self.assertIsNone(plan["facts"]["hyperparameters"]["value"])
            self.assertEqual([s["id"] for s in plan["stages"]],
                             ["acquire", "extract", "plan", "preflight", "baseline", "method", "ablation", "verify", "report"])
            for ev in plan["recipe_evidence"]:
                self.assertEqual(TEXT[ev["char_start"]:ev["char_end"]], ev["quote"])
                self.assertIn(ev["page"], {1, 2})
            for field in ("plan_path", "markdown_path", "html_path"):
                self.assertTrue(Path(plan[field]).is_file())

    def test_identity_alone_abstract_or_matching_title_cannot_authorize_execution(self):
        invalid = [paper(text="Only a title without methods."), paper(access_level="abstract"),
                   paper(arxiv_id="1234.56789", url="https://arxiv.org/abs/1234.56789"),
                   paper(access_level="metadata")]
        for p in invalid:
            with self.subTest(p=p), TemporaryDirectory() as tmp:
                plan = make_plan("复现实验", [p], Path(tmp), recipes=[recipe()])
                self.assertEqual(plan["status"], "needs_evidence")
                self.assertIsNone(plan["recipe_id"])
                self.assertFalse(plan["experiment_executed"])
                self.assertTrue(plan["missing"])

    def test_model_fact_is_located_and_missing_fields_remain_null(self):
        payload = response()
        payload["facts"]["metrics"] = {"value": "比较平均遗憾", "evidence": [
            {"paper_id": "P1", "quote": "compares average regret on the same domain"}]}
        responder = Mock(return_value=payload); responder.calls = []
        with TemporaryDirectory() as tmp:
            plan = make_plan("提取实验条件", [paper()], Path(tmp), "local", respond=responder)
            ev = plan["facts"]["metrics"]["evidence"][0]
            self.assertEqual(ev["page"], 2)
            self.assertEqual(ev["label"], "P2:L1")
            self.assertIsNone(plan["facts"]["dataset"]["value"])
            self.assertEqual(plan["status"], "needs_evidence")

    def test_invented_or_unseen_quotes_fail_closed_but_leave_reviewable_plan(self):
        for quote in ("This exact quotation was invented by the model.", "Hidden method detail that was never shown to the model."):
            long_paper = paper(text=TEXT + "\n" + "x" * 15000 + "\nHidden method detail that was never shown to the model.")
            payload = response()
            payload["facts"]["method"] = {"value": "方法", "evidence": [{"paper_id": "P1", "quote": quote}]}
            responder = Mock(return_value=payload); responder.calls = []
            with self.subTest(quote=quote), TemporaryDirectory() as tmp:
                plan = make_plan("复现", [long_paper], Path(tmp), "local", respond=responder)
                self.assertEqual(plan["status"], "needs_evidence")
                self.assertTrue(plan["errors"])
                self.assertIsNone(plan["facts"]["method"]["value"])
                self.assertTrue(Path(plan["html_path"]).is_file())

    def test_model_cannot_recommend_unregistered_or_mismatched_recipe(self):
        for selected in ("run_shell", "registered-example"):
            responder = Mock(return_value=response(selected)); responder.calls = []
            with TemporaryDirectory() as tmp:
                plan = make_plan("复现", [paper(access_level="abstract")], Path(tmp), "local",
                                 respond=responder, recipes=[recipe()])
                self.assertEqual(plan["status"], "needs_evidence")
                self.assertIsNone(plan["recipe_id"])
                self.assertTrue(plan["errors"])

    def test_model_declining_narrow_recipe_is_not_overridden(self):
        responder = Mock(return_value=response(None)); responder.calls = []
        with TemporaryDirectory() as tmp:
            plan = make_plan("只复现该论文其他未注册实验", [paper()], Path(tmp), "local",
                             respond=responder, recipes=[recipe()])
            self.assertEqual(plan["status"], "needs_evidence")
            self.assertIsNone(plan["recipe_id"])

    def test_unknown_field_produces_complete_design_and_escaped_print_layout(self):
        with TemporaryDirectory() as tmp:
            plan = make_plan("复现 <script>alert(1)</script> 论文", [paper(title="<img src=x onerror=alert(1)>")], Path(tmp))
            rendered = Path(plan["html_path"]).read_text(encoding="utf-8")
            self.assertNotIn("<script>", rendered)
            self.assertNotIn("<img src=x", rendered)
            self.assertIn("&lt;script&gt;", rendered)
            self.assertIn("@media print", rendered)
            self.assertEqual(len(plan["stages"]), 9)
            self.assertEqual(len(plan["experiment_matrix"]), 3)
            self.assertEqual(plan["reproduction_level"], "unavailable")
            saved = json.loads(Path(plan["plan_path"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "needs_evidence")

    def test_empty_sources_and_existing_destination_preserve_unknowns_and_files(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = make_plan("复现一篇尚未提供的论文", [], root)
            self.assertTrue(all(v["value"] is None for v in plan["facts"].values()))
            before = (root / "plan.json").read_bytes()
            with self.assertRaises(PlanError):
                make_plan("another", [], root)
            self.assertEqual((root / "plan.json").read_bytes(), before)

    def test_private_paper_is_not_sent_to_remote_model(self):
        with TemporaryDirectory() as tmp, patch("reproproof.reproduction_plan.live_client") as client:
            with self.assertRaisesRegex(PlanError, "public scholarly"):
                make_plan("复现", [paper(provider="uploaded")], Path(tmp), "deepseek")
            client.assert_not_called()

    def test_model_configuration_failure_still_saves_an_incomplete_plan(self):
        with TemporaryDirectory() as tmp, patch("reproproof.reproduction_plan.live_client", side_effect=PlanError("local model unavailable")):
            plan = make_plan("复现", [paper()], Path(tmp), "local", recipes=[recipe()])
            self.assertEqual(plan["status"], "needs_evidence")
            self.assertIsNone(plan["recipe_id"])
            self.assertIsNone(plan["model"])
            self.assertTrue(Path(plan["html_path"]).is_file())
            self.assertIn("local model unavailable", plan["errors"][0])

    def test_whitespace_and_page_labels_locate_to_exact_source(self):
        p = paper(text="[P3:L4] Algorithm 2\n[P3:L5] AMSG RAD is a registered example.")
        ev = locate_quote(p, "algorithm 2 AMSG RAD is a registered example.")
        self.assertEqual(p["text"][ev["char_start"]:ev["char_end"]], ev["quote"])
        self.assertEqual(ev["page"], 3)
        self.assertEqual(ev["line_start"], 1)
        self.assertEqual(ev["line_end"], 2)


if __name__ == "__main__":
    unittest.main()
