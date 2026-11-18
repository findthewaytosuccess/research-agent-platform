"""Regressions for known false statements, scope substitution, and missing negative results."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.evidence_grounding import assess_statement
from reproproof.ideas import IdeaStore
from reproproof.manuscript import _validate_draft, verified_evidence, write_paper
from reproproof.paper_passages import select_passages
from reproproof.reproduction_plan import FACTS, make_plan, recipe_scope_gap
from reproproof.reproduction_runner import list_recipes
from reproproof.synthesis import validate_synthesis, synthesize


ROOT = Path(__file__).resolve().parents[1]
NEGATIVE = ROOT / "verified_examples/4c9ffbc997f6413ab30bbcc1b5408b0f"


def literature_claim(statement, quote, body=None):
    hit = {"chunk_id":"C1","document_id":"D1","access_level":"fulltext","text":body or quote}
    payload = {"claims":[{"statement":statement,"evidence":[{"chunk_id":"C1","quote":quote}]}],
               "comparisons":[],"hypotheses":[],"gaps":[]}
    return validate_synthesis(payload, [hit])


class EvidenceIntegrityTests(unittest.TestCase):
    def test_pdf_appendix_heading_does_not_hide_a_complete_quote_or_remove_negation(self):
        quote='加入温度补偿后平均误差从 2.0 上升到 3.0。'
        body='[P2:L34] 2\n[P3:L1] 附录 A 独立观测\n[P3:L2] '+quote
        result=literature_claim(quote,quote,body)
        self.assertEqual(len(result['claims']),1)
        self.assertEqual(result['claims'][0]['grounding']['status'],'exact_quote')
        fragment='our method reduced the error by 20%.'
        body='[P3:L1] Appendix A Observations\n[P3:L2] The study did not establish that\n[P3:L3] '+fragment
        result=literature_claim(fragment,fragment,body)
        self.assertFalse(result['claims']);self.assertTrue(result['review_items'])
    def test_contradicted_values_units_directions_and_baselines_are_rejected(self):
        cases = [
            ("加入温度补偿后平均误差从 2.0 降至 1.0。","加入温度补偿后平均误差从 2.0 上升到 3.0。"),
            ("The procedure took 10 ms.", "The procedure took 10 s."),
            ("误差由原始值降低至观察值。","重复试验中记录的误差由原始值上升至观察值。"),
            ("B outperforms A.", "In this experiment A outperforms B."),
        ]
        for statement, quote in cases:
            with self.subTest(statement=statement), self.assertRaises(ValueError):
                assess_statement(statement, [quote])

    def test_ambiguous_numeric_paraphrase_is_withheld_and_extract_is_preserved(self):
        quote = "With a shared random seed, the system required 10 ms."
        result = literature_claim("优化器的速度为 10 ms。", quote)
        self.assertEqual(result["claims"], [])
        self.assertEqual(result["review_items"][0]["grounding"]["status"], "needs_author_review")
        self.assertTrue(result["gaps"])
        extract = literature_claim(quote, quote)
        self.assertEqual(extract["claims"][0]["grounding"]["status"], "exact_quote")

    def test_offline_paired_rule_comparison_cites_both_notes_without_claiming_outcomes(self):
        hits = [{"chunk_id":p.stem,"document_id":p.name,"access_level":"fulltext","provider":"local_file",
                 "text":p.read_text(encoding="utf8")} for p in sorted((ROOT/"examples/project_demo").glob("*.md"))]
        question="比较两份方法笔记的基线重复处理。"
        result=synthesize(question,hits)
        row, = result["comparisons"]
        self.assertEqual(row["grounding"]["status"], "side_by_side_excerpts")
        self.assertEqual(len({ev["chunk_id"] for ev in row["evidence"]}),2)
        for ev in row["evidence"]:
            self.assertIn(ev["quote"],next(h["text"] for h in hits if h["chunk_id"]==ev["chunk_id"]))
            self.assertIn(ev["quote"],row["statement"])
        self.assertFalse(synthesize(question,[{**h,"document_id":"one"} for h in hits])["comparisons"])
        for h in hits:
            h["text"]=h["text"].replace("取算术平均","不取算术平均")
        self.assertFalse(synthesize(question,hits)["comparisons"])

    def test_two_publication_versions_are_not_independent_comparison_evidence(self):
        quote = "Every batch used the same held-out reference."
        hits = [{"chunk_id":"c"+str(i),"document_id":str(i),"access_level":"fulltext","text":quote,
                 "doi":doi} for i,doi in enumerate(["10.1000/foo","https://doi.org/10.1000/FOO"])]
        comparison = {"statement":"两项研究采用相同方法。","evidence":[{"chunk_id":h["chunk_id"],"quote":quote} for h in hits]}
        with self.assertRaisesRegex(ValueError,"distinct papers"):
            validate_synthesis({"claims":[],"comparisons":[comparison],"hypotheses":[],"gaps":[]},hits)

    def test_partial_quote_cannot_reverse_the_original_sentence(self):
        fragment = "our method reduced the error by 20%."
        for separator in (" ", "\n"):
            result = literature_claim(fragment, fragment, "The study did not establish that" + separator + fragment)
            self.assertFalse(result["claims"])
            self.assertTrue(result["review_items"])

    def test_crossed_reproduction_scope_is_blocked_offline_and_with_model(self):
        recipe, = list_recipes()
        paper = {"id":"P","title":recipe["title"],"arxiv_id":"1904.09237","access_level":"fulltext",
                 "text":"\n".join(ref["quote"] for ref in recipe["source_refs"])}
        proposal = {"facts":dict.fromkeys(FACTS),"recommended_recipe":recipe["id"],"missing":[],"experiments":[]}
        for provider in ("offline", "local"):
            with self.subTest(provider=provider), TemporaryDirectory() as temp:
                responder = (lambda _: proposal) if provider == "local" else None
                plan = make_plan("只复现 MNIST 分类准确率，不做一维凸反例。", [paper], temp, provider,
                                 respond=responder, recipes=[recipe])
                self.assertIsNone(plan["recipe_id"])
                self.assertEqual(plan["status"], "needs_evidence")
                self.assertTrue(any("请求的子实验" in gap for gap in plan["missing"]))
        with TemporaryDirectory() as temp:
            plan = make_plan("只复现一维凸反例，排除 MNIST。",[paper],temp,recipes=[recipe])
            self.assertEqual(plan["recipe_id"],recipe["id"])

    def test_scope_does_not_drop_requested_parameters_or_substitute_a_background_example(self):
        recipe, = list_recipes()
        for question in ("请按100步复现一维凸反例，alpha=0.1。", "Use C=7 for the counterexample.",
                         "文中的一维反例仅作背景，我只想复现训练损失曲线。"):
            with self.subTest(question=question):
                self.assertTrue(recipe_scope_gap(question, recipe))
        for question in ("按3000步运行一维反例，alpha=0.5。","复现该论文的一维反例，不是 MNIST。"):
            self.assertIsNone(recipe_scope_gap(question, recipe))

    def test_unseen_paper_appendix_is_retrieved_and_fake_sample_size_rejected(self):
        line = "[P35:L4] Appendix: We studied exactly 10 independent samples."
        paper = {"id":"P","title":"Held-out research","access_level":"fulltext",
                 "text":"This is unrelated background filler.\n"*720 + line}
        def bad(messages):
            candidate = next(c for c in json.loads(messages[1]["content"])["citation_candidates"] if "exactly 10" in c["quote"])
            self.assertEqual(candidate["page"],35)
            result = {"facts":dict.fromkeys(FACTS),"recommended_recipe":None,"missing":[],"experiments":[]}
            result["facts"]["dataset"] = {"value":"样本量为 1000","evidence":[{"paper_id":"P","citation_id":candidate["citation_id"]}]}
            return result
        with TemporaryDirectory() as temp:
            plan=make_plan("提取附录中的样本量",[paper],temp,"local",respond=bad)
            self.assertIsNone(plan["facts"]["dataset"]["value"])
            self.assertTrue(any("1000" in error for error in plan["errors"]))
        ranges=select_passages(paper["text"],"What is the sample size?",6000)
        self.assertTrue(any("exactly 10" in paper["text"][a:b] for a,b in ranges))
        self.assertLessEqual(sum(b-a for a,b in ranges),6000)

    def test_negative_result_reaches_chat_result_paper_and_actual_tex(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            idea = IdeaStore(root/"ideas.sqlite").create({"title":"FT06 排程审计","evidence_paths":[str(NEGATIVE)]})
            result = write_paper(idea["id"],root,provider="offline",formats=("latex",),diagram_engine="none",compile_latex=False)
            draft = json.loads((Path(result["study_dir"])/"manuscript.json").read_text(encoding="utf-8"))
            tex = next(Path(result["study_dir"]).rglob("*.tex")).read_text(encoding="utf-8")
            for target in (result["answer"],json.dumps(draft,ensure_ascii=False),tex):
                for term in ("实验证据 E1", "排程不可行", "mismatch", "J3/op1", "J2/op3", "[21, 22]", "55"):
                    self.assertIn(term,target)

    def test_model_cannot_reinterpret_failed_experiment_as_a_positive_observation(self):
        evidence = {"id":"E1", **verified_evidence(NEGATIVE)}
        p = {"text":"本排程全部工序均满足机器互斥约束。","kind":"observation","evidence_ids":["E1"],"source_ids":[]}
        draft = {"abstract":[p],"sections":[{"heading":h,"paragraphs":[p]} for h in ("背景","方法","局限")]}
        with self.assertRaisesRegex(ValueError,"依据核验记录"):
            _validate_draft(draft,[],[evidence])

    def test_model_receives_claim_verdict_and_interval_for_every_result(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            idea = IdeaStore(root/"ideas.sqlite").create({"title":"核验审计","evidence_paths":[str(NEGATIVE)]})
            def model(messages):
                e, = json.loads(messages[1]["content"])["verified_evidence"]
                self.assertEqual(e["claim"]["expected"],55)
                self.assertEqual(e["status"],"mismatch")
                self.assertIn("J3/op1",e["reason"])
                self.assertEqual(e["metrics"]["overlap_interval"],[21,22])
                para={"text":"依据核验记录。","kind":"observation","source_ids":[],"evidence_ids":["E1"]}
                return {"abstract":[para],"sections":[{"heading":h,"paragraphs":[para]} for h in ("背景","方法","局限")]}
            result=write_paper(idea["id"],root,provider="local",respond=model,formats=("latex",),diagram_engine="none",compile_latex=False)
            manuscript=json.loads((Path(result["study_dir"])/"manuscript.json").read_text(encoding="utf-8"))
            self.assertIn("排程不可行",manuscript["abstract"])
