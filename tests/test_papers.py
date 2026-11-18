import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from reproproof import papers


class PaperTests(unittest.TestCase):
    def setUp(self):
        blocker = patch("urllib.request.OpenerDirector.open",
                        side_effect=AssertionError("unexpected real network request"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def test_metadata_and_abstract_are_not_prematurely_marked_fulltext(self):
        records = papers.parse_europepmc({"resultList": {"result": [
            {"title": "Thermal conductivity", "doi": "10.1234/test", "pmcid": "PMC123", "pubYear": "2025", "isOpenAccess": "Y", "abstractText": "<p>Measured conductivity.</p>"},
            {"title": "No content", "id": "2", "isOpenAccess": "N"}]}})
        self.assertEqual([p["access_level"] for p in records], ["abstract", "metadata"])
        self.assertEqual(records[0]["abstract"], "Measured conductivity.")
        self.assertIsNotNone(records[0]["fulltext_url"])
        self.assertIsNone(records[1]["fulltext_url"])

    def test_arxiv_and_crossref_normalization_and_dedup(self):
        raw = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom"><entry><id>http://arxiv.org/abs/2501.12345v1</id><title>Thermal conductivity</title><published>2025-01-01</published><summary>A result</summary><author><name>Alice</name></author><arxiv:doi>10.1234/test</arxiv:doi></entry></feed>'''
        preprint = papers.parse_arxiv(raw)[0]
        crossref = papers.parse_crossref({"message": {"items": [{"DOI": "10.1234/test", "title": ["Thermal conductivity"], "published": {"date-parts": [[2025]]}}]}})[0]
        selected = papers.deduplicate([crossref, preprint], "thermal conductivity")
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["provider"], "arxiv")
        self.assertEqual(selected[0]["authors"], ["Alice"])

    def test_pmc_fulltext_is_written_with_digest_and_license(self):
        article = b'<article><front><article-meta><article-id pub-id-type="pmc">PMC123</article-id><title-group><article-title>Test</article-title></title-group><permissions><license>CC BY</license></permissions></article-meta></front><body><sec><title>Results</title><p>' + b'Conductivity measured under fixed temperature. ' * 5 + b'</p></sec></body></article>'
        paper = papers.parse_europepmc({"resultList": {"result": [{"title": "Test", "pmcid": "PMC123", "isOpenAccess": "Y", "abstractText": "Abstract only"}]}})[0]
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=article):
            result = papers.fetch_paper(paper, Path(temp))
            self.assertEqual(result["access_level"], "fulltext")
            self.assertEqual(result["license"], "CC BY")
            self.assertIn("Conductivity measured", result["text"])
            self.assertEqual(Path(result["text_path"]).read_text(encoding="utf-8"), result["text"])
            self.assertTrue(Path(result["raw_path"]).is_file())

    def test_failed_fulltext_preserves_abstract_and_metadata_never_becomes_text(self):
        paper = papers.parse_europepmc({"resultList": {"result": [{"title": "T", "pmcid": "PMC123", "isOpenAccess": "Y", "abstractText": "Available abstract"}]}})[0]
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", side_effect=papers.PaperError("HTTP 403")):
            result = papers.fetch_paper(paper, Path(temp))
            self.assertEqual(result["access_level"], "abstract")
            self.assertEqual(result["text"], "Available abstract")
            self.assertIn("HTTP 403", result["errors"][0])
        paper.update(provider="crossref", abstract="", fulltext_url="http://127.0.0.1/secret")
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url") as fetch:
            result = papers.fetch_paper(paper, Path(temp))
            self.assertEqual(result["access_level"], "metadata")
            self.assertEqual(result["text"], "")
            fetch.assert_not_called()

    def test_network_allowlist_size_and_entity_restrictions(self):
        for url in ("file:///etc/passwd", "https://127.0.0.1/", "https://www.ebi.ac.uk.evil.test/", "https://api.crossref.org:8080/works", "https://key@arxiv.org/html/123"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                papers._validate_url(url)
        with self.assertRaises(papers.PaperError):
            papers._xml(b'<!DOCTYPE a [<!ENTITY x "bomb">]><a>&x;</a>')
        with self.assertRaises(papers.PaperError):
            papers._xml('<!DOCTYPE a [<!ENTITY x "bomb">]><a>&x;</a>'.encode("utf-16"))
        response = io.BytesIO(b'x' * 20)
        response.headers = {"Content-Length": "20"}
        opener = Mock(); opener.open.return_value = response
        with patch.object(papers, "MAX_BYTES", 10), patch.object(papers.request, "build_opener", return_value=opener), self.assertRaises(papers.PaperError):
            papers._read_url("https://api.crossref.org/works")

    def test_discovery_is_bounded_and_partial_errors_are_visible(self):
        one = papers._paper("crossref", "Thermal conductivity", [], 2020, "10.1234/a", "https://doi.org/10.1234/a", "Abstract")
        def search(provider, query, limit):
            if provider == "arxiv":
                raise papers.PaperError("Unavailable")
            return [one]
        with patch.object(papers, "_search_one", side_effect=search):
            result = papers.discover_papers("thermal conductivity", 3)
        self.assertEqual(len(result["papers"]), 1)
        self.assertEqual(result["requests"], len(papers.PROVIDERS))
        self.assertEqual(result["errors"][0]["provider"], "arxiv")
        with self.assertRaises(papers.PaperError):
            papers.discover_papers("q", True)
        with self.assertRaises(papers.PaperError):
            papers.discover_papers("q", providers=("unknown",))

    def test_arxiv_html_requires_article_and_drops_active_page_content(self):
        paper = papers._paper("arxiv", "Title", [], 2025, None, "https://arxiv.org/abs/2501.12345",
                              "Abstract", arxiv_id="2501.12345")
        raw = ('<html><head><meta name="citation_arxiv_id" content="2501.12345"></head>'
               '<nav>Navigation not evidence</nav><article><h1>Title</h1><p>'
               + 'Measured polymer conductivity. ' * 30 + '</p><script>malicious()</script></article></html>').encode()
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=raw), \
                patch("reproproof.paper_input._pdf") as pdf:
            result = papers.fetch_paper(paper, Path(temp))
            self.assertEqual(result["access_level"], "fulltext")
            self.assertNotIn("malicious", result["text"])
            self.assertNotIn("Navigation", result["text"])
            pdf.assert_not_called()
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=b'<html><h1>Access denied</h1></html>'), \
                patch("reproproof.paper_input._pdf", side_effect=papers.PaperError("PDF unavailable")):
            result = papers.fetch_paper(paper, Path(temp))
            self.assertEqual(result["access_level"], "abstract")
            self.assertEqual(result["text"], "Abstract")


if __name__ == "__main__":
    unittest.main()
