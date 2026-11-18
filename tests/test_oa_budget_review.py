"""Synthetic regressions for bounded OA requests and conservative publication state."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reproproof import paper_access, paper_input, papers, scholarly_sources
from test_paper_access import DOI, ARXIV, atom_bytes, html_fetch, metadata_fetch, publication, xml_bytes

def loc(url):
    return {"url": url, "provider": "openalex", "format": "html", "version": None, "license": None}

def empty_lookup():
    return {"locations": [], "attempts": [{"provider": "openalex", "status": "no_open_access", "message": "Synthetic result."}]}

class OpenAccessBudgetReviewTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {}, clear=True).start()
        patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("Unexpected network")).start()

    def test_supplemental_explicit_private_flag_survives_accept(self):
        paper = publication("crossref", DOI)
        paper["oa_locations"] = [loc("https://arxiv.org/html/" + ARXIV)]
        def legacy(record, folder):
            return {**html_fetch(record, folder), "public": False} if record["provider"] == "arxiv" else metadata_fetch(record, folder)
        with TemporaryDirectory() as tmp, patch.object(papers, "_read_url", return_value=atom_bytes()), patch.object(scholarly_sources, "lookup_open_access", return_value=empty_lookup()):
            result = paper_access.acquire_paper(paper, tmp, legacy_fetch=legacy)
        self.assertEqual(result["access_level"], "fulltext")
        self.assertIs(result["public"], False)

    def test_version_aliases_do_not_hide_other_repository_at_retention_cap(self):
        paper = publication("crossref", DOI)
        paper["oa_locations"] = [loc(f"https://arxiv.org/pdf/2501.12345v{i}") for i in range(1, 22)] + [loc("https://europepmc.org/articles/PMC123")]
        def read(url):
            return atom_bytes() if "export.arxiv.org" in url else xml_bytes()
        with TemporaryDirectory() as tmp, patch.object(papers, "_read_url", side_effect=read), patch.object(paper_input, "_pdf", side_effect=papers.PaperError("HTTP 404", http_status=404)), patch.object(scholarly_sources, "lookup_open_access", return_value=empty_lookup()):
            result = paper_access.acquire_paper(paper, tmp, legacy_fetch=metadata_fetch)
        self.assertEqual(result["access_level"], "fulltext")
        self.assertEqual(result["acquisition"]["verified_format"], "xml")

    def test_invalid_contact_configuration_does_not_count_as_http_request(self):
        paper = publication("crossref", DOI)
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"UNPAYWALL_EMAIL": "invalid"}), patch.object(scholarly_sources, "_request_json", return_value={"doi": DOI, "best_oa_location": None}) as request:
            result = paper_access.acquire_paper(paper, tmp, legacy_fetch=metadata_fetch)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(result["requests"], 1)

    def test_nine_actual_request_attempts_are_reachable(self):
        paper = publication("europepmc", DOI)
        paper.update(pmcid="PMC123", is_open_access=True)
        paper["oa_locations"] = [loc("https://arxiv.org/pdf/2501.12345v1"), loc("https://arxiv.org/pdf/2501.12346v1")]
        def read(url):
            if "export.arxiv.org" in url:
                identifier = "2501.12346v1" if "2501.12346" in url else ARXIV
                return atom_bytes().replace(ARXIV.encode(), identifier.encode())
            raise papers.PaperError("HTTP 404", http_status=404)
        manual = {"doi": DOI, "best_oa_location": {"is_oa": True, "landing_page_url": "https://publisher.example.org/paper"}}
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@example.org"}), patch.object(papers, "_read_url", side_effect=read) as read_mock, patch.object(paper_input, "_pdf", side_effect=papers.PaperError("HTTP 404", http_status=404)) as pdf_mock, patch.object(scholarly_sources, "_request_json", side_effect=[manual, {"doi": DOI, "is_oa": False}]) as lookup:
            result = paper_access.acquire_paper(paper, tmp, legacy_fetch=papers._fetch_provider_paper)
        actual = read_mock.call_count + pdf_mock.call_count + lookup.call_count
        self.assertEqual((read_mock.call_count, pdf_mock.call_count, lookup.call_count), (5, 2, 2))
        self.assertEqual(actual, 9)
        self.assertEqual(result["requests"], actual)

if __name__ == "__main__":
    unittest.main()

