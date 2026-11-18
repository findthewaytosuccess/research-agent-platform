"""Real configured graph backend, SQLite and retrieval; provider/network boundaries are test doubles."""
import hashlib
from contextlib import closing
import importlib.util
import json
from pathlib import Path
from reproproof.graph_runtime import graph_backend
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.agent import run_agent
from reproproof.rag import RagStore
from reproproof.synthesis import validate_synthesis


ROOT = Path(__file__).resolve().parents[1]


def intent(task="literature_review"):
    return {"intent": task, "query": "thermal conductivity polymer composites", "reason": "Test intent boundary",
            "confidence": 0.99, "model": "test-double", "model_calls": [], "classification_mode": "test_double"}


def papers(level="abstract"):
    return [
        {"id": "doi:10.test/a", "title": "Polymer thermal transport study", "year": 2024,
         "doi": "10.test/a", "url": "https://example.invalid/paper-a", "provider": "test_fixture",
         "abstract": "Thermal conductivity of polymer composites increased with aligned filler.\nMeasurement temperature was fixed at 300 K.",
         "access_level": level},
        {"id": "doi:10.test/b", "title": "Composite conductivity controls", "year": 2025,
         "doi": "10.test/b", "url": "https://example.invalid/paper-b", "provider": "test_fixture",
         "abstract": "Thermal conductivity in polymer composites depends on interface resistance.\nThis study reports an independent comparison at fixed loading.",
         "access_level": level},
    ]


def fake_fetch(paper, dest):
    dest.mkdir(parents=True, exist_ok=True)
    text = paper["abstract"] if paper["access_level"] != "metadata" else ""
    path = dest / (hashlib.sha256(paper["id"].encode()).hexdigest()[:16] + ".txt")
    path.write_text(text, encoding="utf-8")
    return {**paper, "text": text, "text_path": str(path), "raw_path": None,
            "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "errors": []}


def grounded_synthesis(question, hits, provider, **kwargs):
    chosen = {}
    for hit in hits:
        chosen.setdefault(hit["document_id"], hit)
    evidence = [{"chunk_id": h["chunk_id"], "quote": h["text"].splitlines()[0]} for h in chosen.values()]
    value = {"claims": [{"statement": "提供的研究分别讨论填料取向与界面阻力。", "evidence": evidence[:2]}],
             "comparisons": [{"statement": "两篇资料关注不同解释，不能从摘要直接排名材料性能。", "evidence": evidence[:2]}],
             "hypotheses": [], "gaps": ["需要控制一致的样品条件与原始数据。"]}
    return {**validate_synthesis(value, hits), "mode": "test_double", "model_calls": []}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class AgentGraphTests(unittest.TestCase):
    def test_private_idea_disables_remote_intent_search_and_mcp(self):
        from reproproof.ideas import IdeaStore
        with TemporaryDirectory() as tmp:
            out=Path(tmp);idea=IdeaStore(out/'ideas.sqlite').create({'title':'local idea'})
            with patch('reproproof.intent.route_intent',return_value=intent('clarify')) as route:
                result=run_agent('研究这个想法',out,provider='auto',idea_id=idea['id'],
                    intent_provider='jev',network=True,mcp_servers=['remote'],embedding='lexical')
            route.assert_called_once_with('研究这个想法','offline','offline')
            request=load(Path(result['study_dir'])/'request.json')
            self.assertFalse(request['network'])
            self.assertEqual(request['mcp_servers'],[])

    def test_no_network_and_no_sources_returns_specific_gap(self):
        with TemporaryDirectory() as temp, patch("reproproof.intent.classify_intent", return_value=intent()):
            result = run_agent("调研材料文献", Path(temp), provider="offline", network=False, embedding="lexical")
            self.assertEqual(result["status"], "needs_evidence")
            self.assertIn("没有可取阅", result["stop_reason"])

    def test_literature_graph_uses_real_persistent_index_and_grounded_citations(self):
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent()), \
                patch("reproproof.papers.discover_papers", return_value={"papers": papers(), "errors": [], "requests": 1}) as discover, \
                patch("reproproof.papers.fetch_paper", side_effect=fake_fetch), \
                patch("reproproof.synthesis.synthesize", side_effect=grounded_synthesis):
            out = Path(temp)
            result = run_agent("帮我调研聚合物导热文献", out, provider="offline", embedding="lexical")
            study = Path(result["study_dir"])
            self.assertEqual(result["graph"], graph_backend(Path(result["checkpoint"]))[-1])
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["paper_count"], 2)
            self.assertEqual(result["errors"], [])
            self.assertGreaterEqual(result["retrieved_chunks"], 2)
            self.assertEqual(discover.call_count, 1)
            trace = load(study / "graph-trace.json")
            completed = [row["node"] for row in trace if row["status"] == "completed"]
            self.assertEqual(completed, ["classify_intent", "discover", "fetch", "index_documents", "retrieve", "synthesize", "report"])
            hits = load(study / "retrieval.json")
            self.assertEqual({h["document_id"] for h in hits}, {p["id"] for p in papers()})
            synthesis = load(study / "synthesis.json")
            self.assertEqual(len(synthesis["comparisons"]), 1)
            for claim in synthesis["claims"] + synthesis["comparisons"]:
                for evidence in claim["evidence"]:
                    hit = next(h for h in hits if h["chunk_id"] == evidence["chunk_id"])
                    self.assertIn(evidence["quote"], hit["text"])
                    self.assertGreaterEqual(hit["source_line_start"], 1)
            with RagStore(Path(result["database"]), embedding="lexical") as store:
                self.assertEqual(store.stats()["documents"], 2)
                self.assertTrue(store.search("thermal conductivity", document_ids=[papers()[0]["id"]]))
            with closing(sqlite3.connect(result["checkpoint"])) as db:
                table = "checkpoints" if result["graph"] == "LangGraph" else "rp_state"
                self.assertGreater(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
            report = Path(result["report"]).read_text(encoding="utf-8")
            self.assertIn("跨文献比较", report)
            self.assertIn("原文行", report)
            self.assertIn("abstract", report)

    def test_metadata_only_retries_within_two_round_budget_without_fabricated_hits(self):
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent()), \
                patch("reproproof.papers.discover_papers", return_value={"papers": papers("metadata"), "errors": [], "requests": 1}) as discover, \
                patch("reproproof.papers.fetch_paper", side_effect=fake_fetch):
            result = run_agent("帮我调研文献", Path(temp), provider="offline", embedding="lexical", max_rounds=2)
            self.assertEqual(discover.call_count, 2)
            study = Path(result["study_dir"])
            self.assertTrue((study / "search-1.json").is_file())
            self.assertTrue((study / "search-2.json").is_file())
            self.assertFalse((study / "search-3.json").exists())
            self.assertEqual(result["retrieved_chunks"], 0)
            self.assertEqual(result["status"], "needs_evidence")
            self.assertEqual(load(study / "synthesis.json")["claims"], [])
            self.assertIn("未检索到正文或摘要", result["stop_reason"])
            self.assertEqual(result["scientific_status"], "pending_verification")

    def test_second_search_replaces_full_metadata_candidates_with_new_evidence(self):
        old = [{**p, "id": "metadata-only-" + str(i)} for i, p in enumerate(papers("metadata"))]
        found = [{"papers": old, "errors": [], "requests": 1},
                 {"papers": papers(), "errors": [], "requests": 1}]
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent()), \
                patch("reproproof.papers.discover_papers", side_effect=found) as discover, \
                patch("reproproof.papers.fetch_paper", side_effect=fake_fetch), \
                patch("reproproof.synthesis.synthesize", side_effect=grounded_synthesis):
            result = run_agent("帮我调研聚合物导热文献", Path(temp), provider="offline", embedding="lexical",
                               max_rounds=2, paper_limit=2)
            self.assertEqual(discover.call_count, 2)
            self.assertEqual(result["status"], "completed")
            study = Path(result["study_dir"])
            self.assertEqual({p["id"] for p in load(study / "documents.json")}, {p["id"] for p in papers()})
            hits = load(study / "retrieval.json")
            self.assertEqual({h["document_id"] for h in hits}, {p["id"] for p in papers()})
            self.assertTrue(all(h["access_level"] == "abstract" for h in hits))

    def test_provided_case_does_not_override_evidence_review_intent(self):
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent("evidence_review")), \
                patch("reproproof.protocol_builder.draft_protocol") as build, \
                patch("reproproof.workflow.Workflow") as workflow:
            result = run_agent("不要执行，只比较已有证据", Path(temp), provider="offline", embedding="lexical",
                               network=False, sources=[ROOT / "examples/ode/source.md"], cases=[ROOT / "examples/ode/pass.json"])
            self.assertEqual(result["intent"]["intent"], "evidence_review")
            self.assertEqual(result["subclaims"], [])
            build.assert_not_called()
            workflow.assert_not_called()
            trace = load(Path(result["study_dir"]) / "graph-trace.json")
            self.assertNotIn("execute", {t["node"] for t in trace})
            self.assertNotIn("protocol", {t["node"] for t in trace})

    def test_clarify_does_not_index_even_if_sources_are_present(self):
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent("clarify")), \
                patch("reproproof.rag.RagStore") as store:
            result = run_agent("研究一下", Path(temp), provider="offline", embedding="lexical",
                               sources=[ROOT / "examples/ode/source.md"])
            store.assert_not_called()
            self.assertEqual(result["status"], "needs_evidence")
            self.assertEqual(result["paper_count"], 0)
            self.assertEqual(result["retrieved_chunks"], 0)
            trace = load(Path(result["study_dir"]) / "graph-trace.json")
            self.assertEqual([row["node"] for row in trace if row["status"] == "completed"], ["classify_intent", "report"])

    def test_retry_failed_synthesis_resumes_checkpoint_without_refetching(self):
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent()) as classify, \
                patch("reproproof.papers.discover_papers", return_value={"papers": papers(), "errors": [], "requests": 1}) as discover, \
                patch("reproproof.papers.fetch_paper", side_effect=fake_fetch) as fetch:
            out = Path(temp)
            with patch("reproproof.synthesis.synthesize", side_effect=RuntimeError("simulated model protocol failure")):
                partial = run_agent("帮我调研聚合物导热文献", out, provider="offline", embedding="lexical")
            self.assertEqual(partial["status"], "partial")
            self.assertIn("simulated model protocol failure", partial["stop_reason"])
            study = Path(partial["study_dir"])
            with patch("reproproof.synthesis.synthesize", side_effect=grounded_synthesis) as synthesis:
                resumed = run_agent("ignored", out, resume=study, retry_failed=True)
            self.assertEqual(resumed["status"], "completed")
            self.assertEqual(resumed["errors"], [])
            self.assertEqual(synthesis.call_count, 1)
            self.assertEqual(classify.call_count, 1)
            self.assertEqual(discover.call_count, 1)
            self.assertEqual(fetch.call_count, 2)
            backups = list(study.glob("result-before-retry-*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(load(backups[0])["status"], "partial")
            trace = load(study / "graph-trace.json")
            self.assertTrue(any(row["node"] == "synthesize" and row["status"] == "failed" for row in trace))
            self.assertTrue(any(row["node"] == "synthesize" and row["status"] == "completed" for row in trace))

    def test_sqlite_checkpoint_resume_does_not_repeat_completed_network_nodes(self):
        calls = []

        def interrupt_at_retrieve(event):
            calls.append(event)
            if event["node"] == "retrieve" and event["status"] == "running":
                raise RuntimeError("simulated UI shutdown before retrieval")

        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent()) as classify, \
                patch("reproproof.papers.discover_papers", return_value={"papers": papers(), "errors": [], "requests": 1}) as discover, \
                patch("reproproof.papers.fetch_paper", side_effect=fake_fetch) as fetch, \
                patch("reproproof.synthesis.synthesize", side_effect=grounded_synthesis):
            out = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "simulated UI shutdown"):
                run_agent("帮我调研聚合物导热文献", out, provider="offline", embedding="lexical", progress=interrupt_at_retrieve)
            study = next(out.glob("agent-*"))
            self.assertTrue((study / "checkpoints.sqlite").is_file())
            self.assertFalse((study / "result.json").exists())
            result = run_agent("ignored; restored request is authoritative", out, resume=study)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(classify.call_count, 1)
            self.assertEqual(discover.call_count, 1)
            self.assertEqual(fetch.call_count, 2)
            # Reopening a completed graph returns its existing result, no further execution.
            again = run_agent("ignored", out, resume=study)
            self.assertEqual(again, result)
            self.assertEqual(discover.call_count, 1)
            self.assertGreaterEqual(result["retrieved_chunks"], 2)

    def test_natural_question_candidate_routes_into_real_verified_experiment(self):
        draft = {"status": "ready", "case_path": str(ROOT / "examples/ode/pass.json"), "missing": [], "proposal": {}}
        with TemporaryDirectory() as temp, \
                patch("reproproof.intent.classify_intent", return_value=intent("experiment")), \
                patch("reproproof.protocol_builder.draft_protocol", return_value=draft) as build:
            result = run_agent("计算前向欧拉法100步的终点绝对误差是否小于0.005", Path(temp), provider="offline",
                               sources=[ROOT / "examples/ode/source.md"], embedding="lexical", network=False)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(len(result["subclaims"]), 1)
            claim = result["subclaims"][0]
            self.assertEqual(claim["status"], "supported")
            self.assertTrue(claim["verification_recomputed"])
            self.assertEqual(claim["metrics"]["steps"], 100)
            self.assertLess(claim["metrics"]["absolute_error"], 0.005)

    def test_remote_private_source_rejected_before_intent_or_model(self):
        with TemporaryDirectory() as temp, patch("reproproof.intent.classify_intent") as classify:
            root = Path(temp)
            private = root / "lab-private.txt"
            private.write_text("private experimental measurements", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "私有本地文件"):
                run_agent("比较已有证据", root / "runs", sources=[private], provider="deepseek", embedding="lexical")
            classify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
