"""Integration checks use synthetic sources and mocked external network boundaries."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.request import urlopen

from reproproof.agent import run_agent
from reproproof.library import LibraryError, LiteratureLibrary
from reproproof.paper_input import pdf_text, resolve_reference
from reproproof import papers
from reproproof.resource_reporting import paper_access_lines, web_search_lines
from reproproof.scholarly_sources import SourceError
from reproproof.web import WorkbenchServer


ROOT = Path(__file__).resolve().parents[1]


def synthetic_paper():
    return papers._paper(
        "crossref", "Thermal conductivity of polymer composites", ["A Researcher"],
        2025, "10.1234/synthetic", "https://doi.org/10.1234/synthetic",
        "Polymer thermal conductivity depends on filler alignment.\n"
        "Measurements use fixed temperature and comparable loading.")


def fake_fetch(paper, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / "synthetic-source.txt"
    text = paper["abstract"]
    path.write_text(text, encoding="utf-8")
    return {**paper, "text": text, "text_path": str(path),
            "content_sha256": hashlib.sha256(text.encode()).hexdigest(), "errors": []}


def research_intent():
    return {"intent": "literature_review", "query": "thermal conductivity polymers",
            "reason": "Synthetic routing boundary", "confidence": 0.99,
            "model": "test-double", "model_calls": [], "classification_mode": "test_double"}


class ResourceIntegrationTests(unittest.TestCase):
    def test_source_outcomes_distinguish_empty_partial_and_failure(self):
        with patch.object(papers, "_search_one", return_value=[]):
            result = papers.discover_papers("thermal polymers")
        self.assertEqual(result["status"], "no_results")
        self.assertTrue(all(item["status"] == "no_results" for item in result["providers"]))

        def search(provider, query, limit):
            if provider == "openalex":
                raise SourceError("Quota exhausted", "rate_limited", 429)
            return [synthetic_paper()]

        with patch.object(papers, "_search_one", side_effect=search):
            result = papers.discover_papers("thermal polymers")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["errors"][0]["status"], "rate_limited")
        self.assertEqual(len(result["papers"]), 1)
        with patch.object(papers, "_search_one", side_effect=SourceError("Unavailable", "connection_error")):
            result = papers.discover_papers("thermal polymers")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["papers"], [])

    def test_dedup_preserves_open_location_without_promoting_evidence(self):
        first = synthetic_paper()
        second = {**first, "provider": "openalex", "oa_locations": [{
            "url": "https://arxiv.org/pdf/2501.12345", "format": "pdf",
            "provider": "openalex", "version": "submittedVersion", "license": None}]}
        result = papers.deduplicate([first, second])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["access_level"], "abstract")
        self.assertEqual(result[0]["oa_locations"], second["oa_locations"])

    def test_empty_pmc_body_cannot_borrow_length_from_abstract(self):
        raw = b"<article><front><article-meta><abstract>" + b"Abstract only. " * 100
        raw += b"</abstract></article-meta></front><body/></article>"
        with self.assertRaises(papers.PaperError):
            papers._pmc_text(raw)

    def test_malformed_or_html_pdf_never_becomes_text(self):
        for raw in (b"<html>Sign in</html>", b"%PDF-1.7\ninvalid objects"):
            with self.subTest(raw=raw[:15]), self.assertRaises(papers.PaperError):
                pdf_text(raw)

    def test_doi_uses_shared_acquisition_and_rejects_conflicting_identity(self):
        item = {"DOI": "10.1234/synthetic", "title": ["Thermal conductivity"],
                "published": {"date-parts": [[2025]]}}
        with TemporaryDirectory() as tmp:
            found = {**synthetic_paper(), "text": "Available abstract", "public": True}
            with patch("reproproof.paper_input._read_url",
                       return_value=json.dumps({"message": item}).encode()), \
                    patch("reproproof.papers.fetch_paper", return_value=found) as fetch:
                result = resolve_reference("doi:10.1234/synthetic", Path(tmp))
            fetch.assert_called_once()
            self.assertEqual(result["text"], "Available abstract")
            item["DOI"] = "10.1234/wrong"
            with patch("reproproof.paper_input._read_url",
                       return_value=json.dumps({"message": item}).encode()), \
                    patch("reproproof.papers.fetch_paper") as fetch:
                with self.assertRaises(papers.PaperError):
                    resolve_reference("doi:10.1234/synthetic", Path(tmp))
                fetch.assert_not_called()

    def test_library_roundtrip_preserves_acquisition_and_does_not_downgrade(self):
        record = {**synthetic_paper(), "provider": "openalex", "text": "Verified synthetic body.",
                  "access_level": "fulltext", "openalex_id": "https://openalex.org/W123",
                  "version": "publishedVersion", "venue": "Synthetic journal", "cited_by_count": 2,
                  "oa_locations": [{"url": "https://arxiv.org/pdf/2501.12345", "format": "pdf",
                                    "provider": "openalex", "version": "submittedVersion", "license": None}],
                  "acquisition": {"status": "fulltext_acquired", "route": "public_repository",
                                  "verified_format": "pdf", "reason": "Synthetic validated PDF",
                                  "attempts": [{"provider": "arxiv", "status": "fulltext_acquired",
                                                "message": "Parsed synthetic source"}]},
                  "access_options": [{"label": "学校入口", "url": "https://webvpn.xjtu.edu.cn/",
                                      "kind": "institution", "requires_auth": True}]}
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            pid = library.ingest([record])["paper_ids"][0]
            restored = library.get(pid)
            self.assertEqual(restored["acquisition"], record["acquisition"])
            self.assertEqual(restored["access_options"], record["access_options"])
            self.assertTrue(restored["public"])
            self.assertEqual(restored["provenance"][0]["version"], "publishedVersion")
            weaker = {**synthetic_paper(), "acquisition": {
                "status": "abstract_only", "reason": "No new full text", "attempts": []}}
            library.ingest([weaker])
            restored = library.get(pid)
            self.assertEqual(restored["access_level"], "fulltext")
            self.assertEqual(restored["acquisition"]["status"], "fulltext_acquired")

    def test_new_body_replaces_or_clears_previous_acquisition_and_version(self):
        for incoming_version in (None, "submittedVersion"):
            with self.subTest(version=incoming_version), TemporaryDirectory() as tmp:
                library = LiteratureLibrary(Path(tmp) / "library.sqlite")
                first = {**synthetic_paper(), "version": "publishedVersion",
                         "acquisition": {"status": "abstract_only", "attempts": []}}
                pid = library.ingest([first])["paper_ids"][0]
                full = {**synthetic_paper(), "text": "Newly supplied synthetic full body.",
                        "access_level": "fulltext"}
                if incoming_version:
                    full["version"] = incoming_version
                library.ingest([full])
                record = library.get(pid)
                self.assertEqual(record["access_level"], "fulltext")
                self.assertIsNone(record.get("acquisition"))
                self.assertEqual(record.get("version"), incoming_version)

    def test_library_rejects_credential_links_and_false_acquisition_claim(self):
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            with self.assertRaises(LibraryError):
                library.ingest([{**synthetic_paper(), "access_options": [{
                    "label": "bad", "url": "https://publisher.org/article?access_token=synthetic",
                    "kind": "publisher", "requires_auth": False}]}])
            with self.assertRaises(LibraryError):
                library.ingest([{**synthetic_paper(), "acquisition": {
                    "status": "fulltext_acquired", "attempts": []}}])

    def test_web_leads_are_visible_but_never_enter_rag(self):
        web = {"status": "ok", "requests": 1, "errors": [], "results": [{
            "title": "Project implementation", "url": "https://github.com/example/project",
            "snippet": "UNVERIFIED_WEB_SENTINEL", "provider": "brave",
            "evidence_level": "search_snippet"}]}
        with TemporaryDirectory() as tmp, \
                patch("reproproof.intent.classify_intent", return_value=research_intent()), \
                patch("reproproof.papers.discover_papers",
                      return_value={"papers": [synthetic_paper()], "errors": [], "requests": 1}), \
                patch("reproproof.papers.fetch_paper", side_effect=fake_fetch), \
                patch("reproproof.web_search.search_web", return_value=web):
            result = run_agent("调研聚合物导热文献", Path(tmp), provider="offline",
                               network=True, embedding="lexical", max_rounds=1)
            directory = Path(result["study_dir"])
            search = json.loads((directory / "search-1.json").read_text(encoding="utf-8"))
            self.assertEqual(search["web_search"], web)
            report = Path(result["report"]).read_text(encoding="utf-8")
            self.assertIn("UNVERIFIED_WEB_SENTINEL", report)
            documents = json.loads((directory / "documents.json").read_text(encoding="utf-8"))
            self.assertEqual(len(documents), 1)
            self.assertNotIn("UNVERIFIED_WEB_SENTINEL", json.dumps(documents))
            hits = json.loads((directory / "retrieval.json").read_text(encoding="utf-8"))
            self.assertTrue(hits)
            self.assertNotIn("UNVERIFIED_WEB_SENTINEL", json.dumps(hits))

    def test_network_disabled_does_not_call_either_search(self):
        with TemporaryDirectory() as tmp, \
                patch("reproproof.intent.classify_intent", return_value=research_intent()), \
                patch("reproproof.papers.discover_papers") as academic, \
                patch("reproproof.web_search.search_web") as web:
            run_agent("调研聚合物导热文献", Path(tmp), provider="offline",
                      network=False, embedding="lexical")
            academic.assert_not_called()
            web.assert_not_called()

    def test_newly_acquired_private_body_is_blocked_before_remote_synthesis(self):
        def private_fetch(paper, dest):
            return {**fake_fetch(paper, dest), "public": False}
        with TemporaryDirectory() as tmp, \
                patch("reproproof.intent.classify_intent", return_value=research_intent()), \
                patch("reproproof.papers.discover_papers",
                      return_value={"papers": [synthetic_paper()], "errors": [], "requests": 1}), \
                patch("reproproof.web_search.search_web",
                      return_value={"status": "not_configured", "results": [], "errors": [], "requests": 0}), \
                patch("reproproof.papers.fetch_paper", side_effect=private_fetch), \
                patch("reproproof.synthesis.synthesize") as synthesize:
            result = run_agent("调研聚合物导热文献", Path(tmp), provider="deepseek",
                               network=True, embedding="lexical", max_rounds=1)
            synthesize.assert_not_called()
            self.assertIn("非公开", result["stop_reason"].replace("未标为公开", "非公开"))

    def test_catalog_reports_configuration_without_disclosing_values(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {
                "BRAVE_SEARCH_API_KEY": "test-brave-value",
                "OPENALEX_API_KEY": "test-openalex-value",
                "UNPAYWALL_EMAIL": "test@example.org"}):
            server = WorkbenchServer(ROOT, Path(tmp), 0, auth_required=False)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urlopen(f"http://127.0.0.1:{server.server_port}/api/catalog", timeout=5) as response:
                    text = response.read().decode()
                state = json.loads(text)["resource_search"]
                self.assertTrue(state["web_search_configured"])
                self.assertTrue(state["openalex_key_configured"])
                self.assertTrue(state["unpaywall_configured"])
                self.assertEqual(state["institutional_access"], "manual_handoff")
                self.assertNotIn("test-brave-value", text)
                self.assertNotIn("test-openalex-value", text)
                self.assertNotIn("test@example.org", text)
            finally:
                server.shutdown()
                thread.join()
                server.server_close()

    def test_reports_do_not_label_manual_routes_as_acquired_text(self):
        record = {**synthetic_paper(), "acquisition": {
            "status": "abstract_only", "reason": "No full text", "attempts": []},
            "access_options": [{"label": "学校入口", "url": "https://webvpn.xjtu.edu.cn/",
                                "kind": "institution", "requires_auth": True}]}
        output = "\n".join(paper_access_lines(record))
        self.assertIn("当前仅取得摘要", output)
        self.assertIn("不表示已获得权限或全文", output)
        output = "\n".join(web_search_lines({"status": "not_configured", "results": [], "errors": []}))
        self.assertIn("本轮未执行网页搜索", output)


if __name__ == "__main__":
    unittest.main()
