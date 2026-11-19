"""L1 branch and accounting regressions. Synthetic sources and controlled model responses."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.analyst import pilot, retrieval, service
from reproproof.analyst.model import Meter, BudgetError


class Synthetic:
    """Use quoted fixture passages, not canned successful pilot measurements."""

    profile = "local"

    def __init__(self):
        self.calls = []
        self.reads = 0
        self.searches = 0
        self.limit = {"papers_to_read": 6, "search_requests": 0}

    def consume(self, k):
        self.reads += 1

    def summary(self):
        return {"model_calls": len(self.calls), "calls": self.calls, "charged_tokens": 0, "seconds": 0}

    def call(self, role, task, ctx, cap):
        self.calls.append({"role": role})
        if role == "coordinator":
            return dict(
                subquestions=["What split?", "What protocol?", "What budget?"],
                queries=["review measurement", "original method", "metric limits"],
                focus="method metric sample budget",
                wants_design=True,
                pilot_relevant=False,
            )
        if role == "identify_gap":
            return dict(
                need_more=True,
                gap="Which averaging rule?",
                query="metric denominator",
                target_id=ctx["cards"][0]["id"],
                direction="backward",
                provisional="Compare reported scores.",
            )
        if role == "read_sections":
            passage = next(p for p in ctx["passages"] if "method" in p["text"] or "metric" in p["text"])
            return {
                "facts": [
                    dict(
                        field="metric_definition",
                        value=passage["text"],
                        origin="source_explicit",
                        pid=passage["pid"],
                    ),
                    dict(field="resources", value="not grounded", origin="source_explicit", pid="absent"),
                ]
            }
        if role == "compare_studies":
            keys = [c["id"] + ".metric_definition" for c in ctx["cards"]]
            rel = dict(
                left=ctx["cards"][0]["id"],
                right=ctx["cards"][-1]["id"],
                relation="different_conditions",
                dimensions=["aggregation", "budget"],
                sources=[keys[0], keys[-1]],
                reason="Different sampling units",
                needed="Match the test split.",
            )
            return {
                "answer": ctx["cards"][-1]["facts"]["metric_definition"][0],
                "claims": [{"text": "Reported metrics use different denominators", "sources": keys}],
                "relations": [rel],
                "gaps": [{"text": "No matched compute budget", "sources": keys}],
                "changed_from_provisional": "Need matched denominators.",
                "subquestion_status": [],
            }
        if role == "hypotheses":
            keys = [c["id"] + ".metric_definition" for c in ctx["cards"]]
            return {
                "candidates": [
                    {
                        **dict.fromkeys(
                            "gap_id intervention mechanism nearest_work difference rival prediction falsifier test resources cost".split(),
                            "Compare equal budgets",
                        ),
                        "id": "H" + str(i),
                        "sources": keys,
                    }
                    for i in range(4)
                ]
            }
        if role == "critique":
            return {
                "retained": [
                    {
                        **ctx["candidates"][0],
                        "test": "Match both seed count and test split",
                        "rank_reason": "Feasible on CPU",
                    }
                ],
                "decisions": [
                    dict(id="H1", action="remove", reason="Duplicates H0", change="Add matched seed control")
                ],
            }
        if role == "design_experiment":
            return dict(
                research_question="Do seeds matter?",
                controls="Matched seeds",
                primary_metric="macro F1",
                missing=["training tool"],
                tool=None,
            )
        raise AssertionError(role)


class AnalystTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.refs = []
        for title, rule in [
            ("Study Alpha", "mean over instances"),
            ("Study Beta", "best over seeds"),
            ("Study Gamma", "macro mean over traces"),
        ]:
            f = self.root / (title + ".md")
            f.write_text(
                "Abstract: useful scores.\n\nMethods\nThe metric is "
                + rule
                + " in this method. Training budgets differ.\n" * 2,
                encoding="utf8",
            )
            self.refs.append(str(f))

    def run_session(self):
        return service.start_research(
            dict(
                question="Compare protocols and design an experiment",
                materials=self.refs[:2],
                corpus_mode="provided",
                model_profile="local",
            ),
            self.root,
            meter=Synthetic(),
        )

    def test_L1_methods_only_answer_and_grounding(self):
        r = self.run_session()
        self.assertEqual(r["status"], "completed")
        c = next(iter(r["papers"].values()))
        f = c["facts"]["metric_definition"]
        self.assertIn("metric is", f["quote"])
        self.assertNotIn("resources", c["facts"])
        self.assertEqual(Path(c["ref"]).read_bytes().decode("utf8")[f["start"] : f["end"]], f["quote"])

    def test_L1_denominator_conditions_and_actionable_critique(self):
        r = self.run_session()
        self.assertEqual(r["comparison"][0]["relation"], "different_conditions")
        self.assertEqual(len(r["comparison"][0]["sources"]), 2)
        self.assertLess(len(r["hypotheses"]["retained"]), len(r["hypotheses"]["initial"]))
        self.assertIn("seed", r["hypotheses"]["retained"][0]["test"])
        self.assertEqual(r["protocol"]["execution_readiness"], "requires_implementation")

    def test_L1_gap_then_revision_reuses_previous_facts_and_updates_comparison(self):
        first = self.run_session()
        self.assertIn("follow_citations", [a["action"] for a in first["actions"]])
        updated = service.continue_research(
            self.root,
            first["session_id"],
            "Single GPU and matched aggregation",
            [self.refs[2]],
            budget={"model_calls": 12},
            selected="H0",
            meter=Synthetic(),
        )
        self.assertEqual(len(updated["reused"]), 2)
        self.assertEqual(len(updated["papers"]), 3)
        self.assertEqual(updated["protocol"]["hypothesis_id"], "H0")
        self.assertTrue(updated["changes"]["added_facts"])
        self.assertTrue(updated["changes"]["preserved_facts"])
        self.assertEqual(updated["request"]["budget"]["model_calls"], 12)
        self.assertEqual(updated["parent"], first["revision"])

    def test_L1_no_private_file_to_deepseek_or_external_search(self):
        with patch("reproproof.planner.live_client", side_effect=AssertionError), self.assertRaises(
            ValueError
        ):
            service.start_research(
                dict(question="topic", model_profile="deepseek", corpus_mode="provided", materials=self.refs),
                self.root,
            )
        with self.assertRaises(ValueError):
            service.start_research(
                dict(question="topic", model_profile="local", corpus_mode="hybrid", materials=self.refs),
                self.root,
            )

    def test_L1_exact_budget_preflight(self):
        m = Meter("local", {"model_calls": 0}, factory=lambda *a, **kw: self.fail())
        with self.assertRaises(BudgetError):
            m.call("read", "Return JSON", {}, 500)
        self.assertEqual(m.calls, [])

    def test_L1_negative_pilot_demotes_and_permutation_rejection(self):
        ranks = [
            dict(
                id="q",
                question="x",
                V0=["a", "b"],
                V1=["a", "b"],
                V2=["b", "a"],
                seconds=0,
                retrievals=2,
                tokens=0,
                model_calls=2,
            )
        ]
        value = retrieval.score(ranks, {"q": ["a"]})
        self.assertEqual(retrieval.conclusion(value)["priority"], "lower")
        ranks[0]["V2"] = ["invented"]
        with self.assertRaises(ValueError):
            retrieval.score(ranks, {"q": ["a"]})

    def test_L1_hand_metrics_duplicate_docs_and_failed_denominator(self):
        rank = ["n", "gold"] + [str(i) for i in range(8)] + ["gold2"]
        metric = retrieval.metrics(rank, ["gold", "gold2"])
        self.assertEqual(metric["mrr10"], 0.5)
        self.assertEqual(metric["recall10"], 0.5)
        self.assertAlmostEqual(metric["ndcg10"], 0.3868528072)
        with self.assertRaises(ValueError):
            retrieval.metrics(["gold", "gold"], ["gold"])
        ranks = [dict(id="q", question="x", V0=["gold"], seconds=0, retrievals=1, tokens=0, model_calls=1)]
        result = retrieval.score(ranks, {"q": ["gold"]})
        self.assertEqual(result["macro"]["V1"]["recall10"], 0)
        self.assertEqual(result["failures"]["V1"], 1)

    def test_L1_fixture_bm25_rrf_and_no_gold_in_model_calls(self):
        root = Path(__file__).resolve().parents[1] / "examples/analyst"
        corpus, qs, labels = pilot.inputs(root, False)

        class FixtureMeter:
            def __init__(self):
                self.calls = []
                self.tokens = 0

            def call(self, role, task, ctx, cap):
                self.calls.append(role)
                if role == "expand":
                    return {"queries": ["precipitation gauge"]}
                assert set(ctx) == {"query", "candidates"}
                return {"promote": [ctx["candidates"][-1]["id"]]}

        ranks = retrieval.rank_queries(corpus, qs, FixtureMeter())
        out = retrieval.evaluate_frozen(
            ranks,
            labels,
            {"handler": "retrieval_ablation.v1", "queries": [q["id"] for q in qs], "documents": len(corpus)},
            corpus,
            qs,
        )
        self.assertEqual(out["denominator"], len(qs))
        self.assertEqual(set(ranks[0]["V1"]), set(ranks[0]["V2"]))
        ranks[0]["V0"].reverse()
        with self.assertRaises(ValueError):
            retrieval.evaluate_frozen(
                ranks,
                labels,
                {
                    "handler": "retrieval_ablation.v1",
                    "queries": [q["id"] for q in qs],
                    "documents": len(corpus),
                },
                corpus,
                qs,
            )
