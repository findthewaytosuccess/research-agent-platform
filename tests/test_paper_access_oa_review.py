"""Bounded OA fallback regressions using synthetic repository responses only."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof import paper_access, paper_input, papers, scholarly_sources
from test_paper_access import (ARXIV, DOI, TITLE, atom_bytes, metadata_fetch,
                               publication, xml_bytes)


def location(url, version=None, license_value=None):
    return {"url": url, "provider": "openalex", "format": "html",
            "version": version, "license": license_value}


def lookup_result(*locations):
    return {"locations": list(locations), "attempts": [{"provider": "openalex",
            "status": "candidates_found" if locations else "no_open_access",
            "message": "Synthetic DOI lookup result."}]}


class OpenAccessFallbackReviewTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {}, clear=True).start()
        patch("urllib.request.OpenerDirector.open",
              side_effect=AssertionError("unexpected real network request")).start()

    def acquire(self, paper, path, fetch=metadata_fetch):
        return paper_access.acquire_paper(paper, path, legacy_fetch=fetch)

    def assert_fulltext(self, result):
        self.assertEqual(result["access_level"], "fulltext")
        self.assertEqual(result["acquisition"]["status"], "fulltext_acquired")
        self.assertEqual(result["acquisition"]["verified_format"], "xml")
        self.assertTrue(result["raw_sha256"])
        self.assertEqual(Path(result["text_path"]).read_text(), result["text"])

    def test_manual_only_discovery_locations_allow_bounded_doi_fallback(self):
        paper = publication("crossref", DOI)
        manual = location("https://publisher.example/open-paper", "publishedVersion")
        paper["oa_locations"] = [manual]
        reviewed = location("https://pmc.ncbi.nlm.nih.gov/articles/PMC123/", "acceptedVersion")
        with TemporaryDirectory() as tmp, \
                patch.object(scholarly_sources, "lookup_open_access", return_value=lookup_result(reviewed)) as lookup, \
                patch.object(papers, "_read_url", return_value=xml_bytes()) as read:
            result = self.acquire(paper, tmp)
            self.assert_fulltext(result)
        lookup.assert_called_once_with(DOI)
        read.assert_called_once_with(papers.PMC_ROOT + "PMC123/fullTextXML")
        self.assertEqual(result["requests"], 2)
        self.assertIn(manual["url"], [option["url"] for option in result["access_options"]])
        self.assertEqual(result["version"], "acceptedVersion")

    def test_reviewed_repository_not_hidden_by_first_four_manual_candidates(self):
        paper = publication("crossref", DOI)
        manuals = [location(f"https://publisher.example/open/{i}") for i in range(5)]
        paper["oa_locations"] = manuals + [location("https://europepmc.org/articles/PMC123")]
        with TemporaryDirectory() as tmp, \
                patch.object(scholarly_sources, "lookup_open_access", return_value=lookup_result()) as lookup, \
                patch.object(papers, "_read_url", return_value=xml_bytes()) as read:
            result = self.acquire(paper, tmp)
            self.assert_fulltext(result)
        lookup.assert_not_called()
        read.assert_called_once_with(papers.PMC_ROOT + "PMC123/fullTextXML")
        self.assertEqual(result["requests"], 1)

    def test_failed_discovery_repository_allows_one_doi_supplement(self):
        paper = publication("crossref", DOI)
        paper["oa_locations"] = [location("https://europepmc.org/articles/PMC123")]
        supplement = location("https://pmc.ncbi.nlm.nih.gov/articles/PMC124/")
        responses = [papers.PaperError("HTTP 404", http_status=404), xml_bytes(pmcid="PMC124")]
        with TemporaryDirectory() as tmp, \
                patch.object(scholarly_sources, "lookup_open_access", return_value=lookup_result(supplement)) as lookup, \
                patch.object(papers, "_read_url", side_effect=responses) as read:
            result = self.acquire(paper, tmp)
            self.assert_fulltext(result)
        lookup.assert_called_once_with(DOI)
        self.assertEqual([c.args[0] for c in read.call_args_list], [
            papers.PMC_ROOT + "PMC123/fullTextXML", papers.PMC_ROOT + "PMC124/fullTextXML"])
        self.assertEqual(result["requests"], 3)

    def test_candidate_dedupe_and_request_budgets_still_hold(self):
        paper = publication("crossref", DOI)
        paper["oa_locations"] = [location("https://arxiv.org/pdf/" + ARXIV),
                                 location("https://arxiv.org/abs/2501.12345v2"),
                                 location("https://export.arxiv.org/pdf/2501.12345"),
                                 location("https://europepmc.org/articles/PMC123"),
                                 location("https://europepmc.org/articles/PMC124")]
        lookup_copy = [location("https://arxiv.org/html/2501.12345v3"),
                       location("https://pmc.ncbi.nlm.nih.gov/articles/PMC123/"),
                       location("https://europepmc.org/articles/PMC125")]

        def read(url):
            if url.startswith("https://export.arxiv.org/api/query?"):
                return atom_bytes()
            raise papers.PaperError("HTTP 404", http_status=404)

        def legacy(record, dest):
            result = metadata_fetch(record, dest)
            if record["provider"] == "arxiv":
                result.update(requests=1, errors=["HTTP 404"])
            return result

        with TemporaryDirectory() as tmp, \
                patch.object(scholarly_sources, "lookup_open_access", return_value=lookup_result(*lookup_copy)) as lookup, \
                patch.object(papers, "_read_url", side_effect=read) as transport, \
                patch.object(paper_input, "_pdf", side_effect=papers.PaperError("HTTP 404", http_status=404)) as pdf:
            result = self.acquire(paper, tmp, legacy)
        self.assertEqual(result["access_level"], "abstract")
        self.assertEqual(result["acquisition"]["status"], "abstract_only")
        self.assertIsNone(result["acquisition"]["verified_format"])
        lookup.assert_called_once_with(DOI)
        metadata_calls = [c for c in transport.call_args_list if "export.arxiv.org" in c.args[0]]
        pmc_calls = [c for c in transport.call_args_list if c.args[0].startswith(papers.PMC_ROOT)]
        self.assertEqual(len(metadata_calls), 1)
        self.assertEqual(len(pmc_calls), 1)
        self.assertEqual(pdf.call_count, 1)
        self.assertEqual(result["requests"], 5)
        self.assertEqual(paper_access.MAX_LOCATIONS, 4)
        self.assertEqual(paper_access.MAX_REPOSITORY_FETCHES, 2)

    def test_rate_limited_host_is_not_immediately_retried(self):
        for repository in ("europepmc", "arxiv"):
            with self.subTest(repository=repository), TemporaryDirectory() as tmp:
                paper = publication("crossref", DOI)
                urls = (["https://europepmc.org/articles/PMC123", "https://europepmc.org/articles/PMC124"]
                        if repository == "europepmc" else
                        ["https://arxiv.org/abs/2501.12345v1", "https://arxiv.org/abs/2501.12346v1"])
                paper["oa_locations"] = [location(url) for url in urls]
                with patch.object(scholarly_sources, "lookup_open_access", return_value=lookup_result(*paper["oa_locations"])) as lookup, \
                        patch.object(papers, "_read_url", side_effect=papers.PaperError("HTTP 429", http_status=429)) as read, \
                        patch.object(paper_input, "_pdf") as pdf:
                    result = self.acquire(paper, tmp)
                self.assertEqual(read.call_count, 1)
                pdf.assert_not_called()
                lookup.assert_called_once_with(DOI)
                self.assertEqual(result["access_level"], "abstract")
                self.assertIn("rate_limited", [a["status"] for a in result["acquisition"]["attempts"]])

    def test_doi_identity_mismatch_never_upgrades_to_fulltext(self):
        paper = publication("crossref", DOI)
        wrong = {"doi": "https://doi.org/10.1234/another-paper", "open_access": {"is_oa": True},
                 "best_oa_location": {"is_oa": True, "landing_page_url": "https://europepmc.org/articles/PMC123"}}
        with TemporaryDirectory() as tmp, \
                patch.object(scholarly_sources, "_request_json", return_value=wrong) as lookup, \
                patch.object(papers, "_read_url") as read:
            result = self.acquire(paper, tmp)
        lookup.assert_called_once()
        read.assert_not_called()
        self.assertEqual(result["doi"], DOI)
        self.assertEqual(result["title"], TITLE)
        self.assertEqual(result["access_level"], "abstract")
        self.assertEqual(result["acquisition"]["status"], "abstract_only")
        self.assertIsNone(result["acquisition"]["verified_format"])
        self.assertIn("identity_mismatch", [a["status"] for a in result["acquisition"]["attempts"]])


if __name__ == "__main__":
    unittest.main()
