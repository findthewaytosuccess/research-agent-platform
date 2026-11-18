"""Independent regression fixtures for PR #1's OA discovery review.

All external responses are synthetic; these checks do not contact an API.
"""
import os
import unittest
from unittest.mock import patch

from reproproof import scholarly_sources as sources


DOI = "10.1234/review"
PMC = "https://pmc.ncbi.nlm.nih.gov/articles/PMC1234567/"
ARXIV = "https://arxiv.org/pdf/2501.12345v1"
PUBLISHER = "https://publisher.example.org/article/review"


def openalex_work(**changes):
    work = {
        "id": "https://openalex.org/W12345", "doi": "https://doi.org/" + DOI,
        "title": "Synthetic Conductivity Measurements in Layered Materials",
        "publication_year": 2025,
        "abstract_inverted_index": {"Synthetic": [0], "abstract.": [1]},
        "open_access": {"is_oa": True, "oa_status": "green"},
        "best_oa_location": {
            "is_oa": True, "landing_page_url": PUBLISHER,
            "version": "publishedVersion", "license": "publisher-license"},
        "locations": [],
    }
    work.update(changes)
    return work


def unpaywall_work(**changes):
    work = {"doi": DOI, "is_oa": True, "best_oa_location": {
        "url_for_landing_page": PMC, "version": "acceptedVersion", "license": "cc-by"}}
    work.update(changes)
    return work


class ScholarlySourceReviewTests(unittest.TestCase):
    def test_openalex_search_includes_and_parses_multiple_locations(self):
        work = openalex_work(locations=[
            {"is_oa": True, "landing_page_url": PMC, "version": "acceptedVersion"},
            {"is_oa": True, "pdf_url": ARXIV, "version": "submittedVersion"},
            {"is_oa": False, "pdf_url": "https://publisher.example.org/closed.pdf"},
        ])
        with patch.object(sources, "_request_json", return_value={"results": [work]}) as read:
            paper = sources.search_openalex("layered materials", 1)[0]
        self.assertIn("locations", read.call_args.args[2]["select"].split(","))
        self.assertEqual({x["url"] for x in paper["oa_locations"]}, {PUBLISHER, PMC, ARXIV})
        self.assertEqual(paper["access_level"], "abstract")
        self.assertIsNone(paper["fulltext_url"])
        self.assertEqual(read.call_count, 1)

    def test_unpaywall_can_find_reviewed_repository_when_openalex_only_has_manual_links(self):
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@example.org"}, clear=True), \
                patch.object(sources, "_request_json", side_effect=[openalex_work(), unpaywall_work()]) as read:
            result = sources.lookup_open_access(DOI)
        self.assertEqual(read.call_count, 2)
        self.assertEqual([call.args[0] for call in read.call_args_list], ["openalex", "unpaywall"])
        self.assertEqual({x["url"] for x in result["locations"]}, {PUBLISHER, PMC})
        self.assertEqual(result["locations"][0]["url"], PMC)
        self.assertEqual(result["locations"][0]["provider"], "unpaywall")
        self.assertEqual(result["locations"][0]["version"], "acceptedVersion")
        self.assertEqual([x["status"] for x in result["attempts"]], ["candidates_found", "candidates_found"])

    def test_discovery_only_does_not_claim_acquired_version(self):
        with patch.object(sources, "_request_json", return_value={"results": [openalex_work()]}):
            paper = sources.search_openalex("layered materials", 1)[0]
        self.assertIsNone(paper.get("version"))
        self.assertIsNone(paper.get("license"))
        self.assertEqual(paper["oa_locations"][0]["version"], "publishedVersion")
        self.assertEqual(paper["oa_locations"][0]["license"], "publisher-license")
        self.assertEqual(paper["access_level"], "abstract")

    def test_reviewed_location_survives_adapter_location_cap(self):
        copies = [{"is_oa": True, "landing_page_url": f"https://publisher.example.org/copy/{i}"}
                  for i in range(25)]
        copies.append({"is_oa": True, "landing_page_url": PMC, "version": "acceptedVersion"})
        result = sources._openalex_locations(openalex_work(locations=copies))
        self.assertEqual(len(result), sources.MAX_LOCATIONS)
        self.assertEqual(result[0]["url"], PMC)
        self.assertEqual(len({x["url"] for x in result}), len(result))

    def test_arxiv_version_aliases_do_not_fill_adapter_location_cap(self):
        copies = [{"is_oa": True, "pdf_url": f"https://arxiv.org/pdf/2501.12345v{i}",
                   "version": "submittedVersion", "license": "cc-by"}
                  for i in range(1, 22)]
        copies.append({"is_oa": True, "landing_page_url": PMC,
                       "version": "acceptedVersion", "license": "cc-by-nc"})
        result = sources._openalex_locations(openalex_work(locations=copies))
        self.assertEqual(len(result), sources.MAX_LOCATIONS)
        self.assertEqual([item["url"] for item in result[:2]], [ARXIV, PMC])
        self.assertEqual(result[0]["version"], "submittedVersion")
        self.assertEqual(result[1]["version"], "acceptedVersion")
        self.assertEqual(result[1]["license"], "cc-by-nc")
        self.assertIn("https://arxiv.org/pdf/2501.12345v2", [item["url"] for item in result])

    def test_manual_links_survive_unconfigured_or_failed_supplement(self):
        cases = [({}, None, "not_configured"),
                 ({"UNPAYWALL_EMAIL": "contact@example.org"},
                  sources.SourceError("Rate limited.", "rate_limited", 429), "rate_limited"),
                 ({"UNPAYWALL_EMAIL": "contact@example.org"},
                  sources.SourceError("Authentication required.", "auth_required", 401), "auth_required")]
        for env, failure, status in cases:
            with self.subTest(status=status), patch.dict(os.environ, env, clear=True), \
                    patch.object(sources, "_request_json", side_effect=[openalex_work(), failure]) as read:
                result = sources.lookup_open_access(DOI)
            self.assertEqual([x["url"] for x in result["locations"]], [PUBLISHER])
            self.assertEqual(result["attempts"][-1]["status"], status)
            self.assertEqual(read.call_count, 1 if failure is None else 2)

    def test_supplement_doi_conflict_cannot_add_foreign_candidates(self):
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@example.org"}, clear=True), \
                patch.object(sources, "_request_json", side_effect=[
                    openalex_work(), unpaywall_work(doi="10.1234/other")]) as read:
            result = sources.lookup_open_access(DOI)
        self.assertEqual(read.call_count, 2)
        self.assertEqual([x["url"] for x in result["locations"]], [PUBLISHER])
        self.assertEqual(result["attempts"][-1]["status"], "identity_mismatch")

    def test_lookup_candidate_merge_is_deduplicated_and_bounded(self):
        unpaywall = unpaywall_work(oa_locations=[
            {"url_for_landing_page": PMC}, {"url_for_landing_page": PUBLISHER},
            *[{"url_for_landing_page": f"https://archive.example.org/item/{i}"} for i in range(40)]])
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@example.org"}, clear=True), \
                patch.object(sources, "_request_json", side_effect=[openalex_work(), unpaywall]) as read:
            result = sources.lookup_open_access(DOI)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(len(result["locations"]), sources.MAX_LOCATIONS)
        self.assertEqual(len({x["url"] for x in result["locations"]}), len(result["locations"]))
        self.assertEqual(result["locations"][0]["url"], PMC)
        self.assertEqual(result["locations"][0]["provider"], "unpaywall")


if __name__ == "__main__":
    unittest.main()
