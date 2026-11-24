from http.client import IncompleteRead
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from reproproof import paper_input, papers, scholarly_sources
from reproproof.agent import run_agent
from reproproof.library import LiteratureLibrary
from reproproof.web import chat_answer


class LiteratureStabilityTests(unittest.TestCase):
    def test_crossref_hits_must_match_the_topic_before_fetch_and_rag(self):
        question = "帮我调研 polymer composites thermal conductivity 的相关文献，比较研究方法、证据及仍需验证的问题。"
        topic = "polymer composites thermal conductivity"
        def paper(key, title, abstract=""):
            return papers._paper("crossref", title, [], 2024, "10.1234/"+key, "https://doi.org/10.1234/"+key, abstract)

        wrong = [paper("door", "基于侧碰安全性的车门开启问题研究及其结构优化与验证", "比较研究方法、证据及仍需验证的问题。"),
                 paper("copper", "Thermal conductivity of pure copper", "We compare two measurement methods."),
                 paper("archive", "基于证据性的数字档案真实性验证方法研究")]
        article = paper("matched", "Measuring the thermal conductivity of a polymer composite",
                        "We measured the thermal conductivity of a polymer composite in two orientations.")
        metadata = paper("citation", "Thermal conductivity of polymer composites under compression")
        def search(source, query, limit):
            if source == "openalex":
                raise papers.PaperError("limited", "rate_limited", 429)
            return [*wrong, article, metadata] if source == "crossref" else []
        def fetch(p, folder):
            return {**p, "text":p["abstract"]}
        with TemporaryDirectory() as tmp, patch.object(papers, "_search_one", side_effect=search), \
             patch.object(papers, "fetch_paper", side_effect=fetch) as fetcher, \
             patch("reproproof.web_search.search_web", return_value={}):
            result = run_agent(question, Path(tmp), provider="offline", network=True,
                               embedding="lexical", paper_limit=5, max_rounds=2)
            study = Path(result["study_dir"])
            first = json.loads((study/"search-1.json").read_bytes())
            self.assertEqual(first["query"],topic)
            self.assertEqual({p["id"] for p in first["relevance"]["excluded"]},{p["id"] for p in wrong})
            self.assertEqual({call.args[0]["id"] for call in fetcher.call_args_list},{article["id"],metadata["id"]})
            self.assertEqual({d["id"] for d in json.loads((study/"documents.json").read_bytes())},
                             {article["id"],metadata["id"]})
            self.assertEqual({v["document_id"] for v in json.loads((study/"retrieval.json").read_bytes())},{article["id"]})
            answer = chat_answer(result, study, "")
            self.assertIn("(https://doi.org/10.1234/matched)", answer)
            self.assertIn("题录", answer)
            self.assertIn("摘要摘录", answer)
            self.assertIn("OpenAlex（限流）", answer)
            self.assertNotIn("车门", answer)
            self.assertNotIn("车门", (study/"research.md").read_text(encoding="utf8"))

    def test_unrelated_results_on_retry_never_enter_the_bibliography(self):
        calls = []
        def source(name, query, limit):
            calls.append(query)
            return [papers._paper("crossref", "Research methods and evidence review", [], 2020, None, None, "")]
        with TemporaryDirectory() as tmp, patch.object(papers, "_search_one", side_effect=source), \
             patch.object(papers, "fetch_paper") as fetch, patch("reproproof.web_search.search_web", return_value={}):
            result = run_agent("调研 wind power forecasting 的相关文献，比较研究方法。", Path(tmp),
                               provider="offline", embedding="lexical", network=True, max_rounds=2)
            self.assertEqual(len(set(calls)), 2)
            fetch.assert_not_called()
            study = Path(result["study_dir"])
            second = json.loads((study/"search-2.json").read_bytes())
            self.assertEqual(second["relevance"]["topic"], "wind power forecasting")
            self.assertEqual(second["status"], "no_results")
            self.assertEqual(result["status"], "needs_evidence")
            self.assertEqual(result["retrieved_chunks"], 0)
            self.assertIn("没有取得", chat_answer(result, study, ""))
            self.assertNotIn("Research methods", (study/"research.md").read_text(encoding="utf8"))

    def test_offline_excerpt_uses_the_recorded_abstract_instead_of_a_pdf_byline(self):
        from reproproof.resource_reporting import offline_search_answer
        topic = "polymer composites thermal conductivity"
        doc = {**papers._paper("arxiv", "Thermal conductivity in polymer nanocomposites", [], 2020, None, None,
                               "Polymer composites are important. We measured the thermal conductivity of each sample."),
               "access_level": "fulltext"}
        headings = [{"document_id": doc["id"], "text": doc["title"] + " by Author Name"}]
        self.assertEqual(papers.screen_discovery([{**doc,"abstract":""}], topic)[0][0]["id"], doc["id"])
        answer = offline_search_answer(topic, [doc], headings, [], [])
        self.assertIn("摘要摘录：We measured", answer)
        self.assertNotIn("Author Name", answer)

    def test_exact_title_wins_over_attachment_and_similar_paper(self):
        title = "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding"
        attachment = {"type": "component", "DOI": "10.1234/attachment", "title": [title]}
        related = {"type": "journal-article", "DOI": "10.1234/related", "title": ["Spectrum " + title],
                   "abstract": title}
        original = {"type": "proceedings-article", "DOI": "10.18653/v1/N19-1423", "title": [title],
                    "author": None, "license": [None], "published": {"date-parts": [None]}}
        payload = {"message": {"items": [attachment, related, {"title": {}}, original]}}
        with patch.object(papers, "_read_url", return_value=json.dumps(payload).encode()) as read:
            result = papers.discover_papers(title.upper(), 1, ("crossref",))
        self.assertEqual([p["doi"] for p in result["papers"]], ["10.18653/v1/n19-1423"])
        read.assert_called_once()
        self.assertGreater(int(parse_qs(urlsplit(read.call_args.args[0]).query)["rows"][0]), 1)
        self.assertNotIn(attachment["DOI"], [p["doi"] for p in papers.parse_crossref(payload, for_discovery=True)])
        self.assertEqual(papers.parse_crossref(payload)[0]["doi"], attachment["DOI"])

    def test_broad_topic_shared_by_multiple_titles_keeps_relevant_fulltext(self):
        topic = "wind power forecasting"
        chapters = [papers._paper("crossref", topic, [], 2020, "10.1234/" + ident, None, "")
                    for ident in ("chapter1", "chapter2")]
        article = papers._paper("arxiv", "Probabilistic wind power forecasting", [], 2020, None, None,
                                "Uncertainty in wind power forecasting", arxiv_id="2001.12345",
                                fulltext_url="https://arxiv.org/html/2001.12345")
        self.assertEqual(papers.deduplicate([*chapters, article], topic)[0]["id"], article["id"])

    def test_malformed_source_does_not_discard_other_sources(self):
        def read(url):
            if "ebi.ac.uk" in url:
                return json.dumps({"resultList": {"result": [
                    {"title": {}, "id": "bad"}, {"title": "Example", "id": "1", "authorList": None}]}}).encode()
            if "arxiv.org" in url:
                return b"<html/>"
            return b'{"message": null}'

        with patch.object(papers, "_read_url", side_effect=read):
            found = papers.discover_papers("Example", 1, ("arxiv", "crossref", "europepmc"))
        self.assertEqual(found["status"], "partial")
        self.assertEqual(found["papers"][0]["title"], "Example")
        self.assertEqual([s["status"] for s in found["providers"]], ["invalid_response", "invalid_response", "ok"])

    def test_interrupted_search_retries_once_and_respects_rate_limits(self):
        attempts = {"crossref": 0, "arxiv": 0, "openalex": 0}
        def search(name, query, limit):
            attempts[name] += 1
            if name == "openalex":
                raise papers.PaperError("Rate limited", "rate_limited")
            if name == "arxiv" or attempts[name] == 1:
                raise papers.PaperError("Interrupted", "connection_error")
            return [papers._paper(name, "Forecasting", [], 2020, "10.1234/test", None, "")]

        with patch.object(papers, "_search_one", side_effect=search):
            result = papers.discover_papers("Forecasting", 1, tuple(attempts))
        self.assertEqual(attempts, {"crossref": 2, "arxiv": 2, "openalex": 1})
        self.assertEqual(result["requests"], 5)
        self.assertEqual([s["attempts"] for s in result["providers"]], [2, 2, 1])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["papers"][0]["doi"], "10.1234/test")

    def test_incomplete_transfers_are_source_failures(self):
        calls = [(papers._read_url, ("https://api.crossref.org/works",), papers.PaperError),
                 (paper_input._read_pdf_bytes, ("https://arxiv.org/pdf/1904.09237",), papers.PaperError),
                 (scholarly_sources._request_json, ("openalex", "/works"), scholarly_sources.SourceError)]
        for read, args, failure in calls:
            for mode in ("short", "interrupted"):
                with self.subTest(read=read.__name__, mode=mode):
                    response = io.BytesIO(b"%PDF-part")
                    response.headers = {"Content-Length": "99"}
                    if mode == "interrupted":
                        response.read = Mock(side_effect=IncompleteRead(b"", 99))
                    opener = Mock()
                    opener.open.return_value = response
                    with patch("urllib.request.build_opener", return_value=opener), self.assertRaises(failure) as error:
                        read(*args)
                    self.assertEqual(error.exception.status, "connection_error")

    def test_organization_counts_only_current_search_and_reports_outages(self):
        query = "wind forecasting"
        record = papers._paper("crossref", query, [], 2024, "10.1234/wind", None, "Abstract")
        limited = papers.PaperError("Too many requests", "rate_limited", 429)
        with TemporaryDirectory() as tmp, patch("reproproof.web_search.search_web", return_value={}), \
                patch.object(papers, "fetch_paper", side_effect=lambda p, dest: dict(p)):
            out = Path(tmp)
            lib = LiteratureLibrary(out / "library.sqlite")

            def run(returned):
                def search(name, query, limit):
                    if name == "openalex" or returned is None:
                        raise limited
                    return returned if name == "crossref" else []
                with patch.object(papers, "_search_one", side_effect=search):
                    result = run_agent("整理文献：" + query, out, provider="offline", embedding="lexical",
                                       collection="Wind", paper_limit=1)
                study = Path(result["study_dir"])
                saved = json.loads((study / "search-1.json").read_text(encoding="utf-8"))
                return result, chat_answer(result, study, ""), saved

            first, answer, saved = run([record])
            self.assertEqual(first["status"], "completed")
            self.assertEqual(saved["status"], "partial")
            self.assertIn("OpenAlex（限流）", answer)
            self.assertIn("本轮归档 1 篇", answer)
            again, _, _ = run([record])
            self.assertEqual(again["organized"]["ingest"]["added"], 0)
            self.assertEqual(again["status"], "completed")
            empty, answer, saved = run([])
            self.assertEqual(saved["status"], "partial")
            self.assertEqual(empty["status"], "needs_evidence")
            self.assertIn("未取得匹配", answer)
            self.assertIn("OpenAlex（限流）", answer)
            failed, answer, saved = run(None)
            self.assertEqual(failed["status"], "needs_evidence")
            self.assertEqual(saved["status"], "failed")
            self.assertIn("均未能完成请求", answer)
            self.assertEqual(len(lib.list("Wind")), 1)
