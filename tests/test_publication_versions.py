import copy
from itertools import permutations
import unittest
from unittest.mock import patch
from reproproof import papers


def record(provider, doi=None, arxiv=None, authors=None, year=2024, title="Battery thermal dynamics"):
    return papers._paper(provider, title, authors if authors is not None else ["Jane Smith", "Wei Ma"], year,
                         doi, ("https://arxiv.org/abs/" + arxiv if arxiv else "https://doi.org/" + (doi or "")), "Abstract",
                         arxiv_id=arxiv, fulltext_url="https://arxiv.org/html/" + arxiv if arxiv else None)


class PublicationVersionTests(unittest.TestCase):
    def test_journal_and_preprint_with_matching_title_authors_and_adjacent_years(self):
        preprint = record("arxiv", arxiv="2401.34567v2")
        journal = record("crossref", "10.1234/journal", authors=["Smith J", "Ma W"], year=2025,
                         title="Battery Thermal Dynamics.")
        unique = papers.deduplicate([journal, preprint])
        self.assertEqual(len(unique), 1)
        self.assertEqual(unique[0]["provider"], "arxiv")
        self.assertEqual(unique[0]["doi"], journal["doi"])
        self.assertEqual(len(unique[0]["provenance"]), 2)
        self.assertIsNone(preprint["doi"])

    def test_versions_change_title_and_still_match_hard_id(self):
        before = record("arxiv", arxiv="2401.34567v1")
        after = record("arxiv", arxiv="2401.34567v3", title="Updated study title")
        doi_record = record("crossref", "10.48550/arXiv.2401.34567")
        unique = papers.deduplicate([before, doi_record, after])
        self.assertEqual(len(unique), 1)
        self.assertEqual(unique[0]["arxiv_id"], "2401.34567v3")
        self.assertTrue(papers.same_publication({"url": before["url"]}, {"url": after["url"]}))

    def test_distinct_doi_even_for_same_title_and_authors_and_ambiguous_missing_doi(self):
        left = record("crossref", "10.1234/one")
        right = record("crossref", "10.1234/two")
        no_doi = record("arxiv", arxiv="2401.34567")
        for rows in ([left, no_doi, right], [right, left, no_doi], [no_doi, right, left]):
            self.assertEqual(len(papers.deduplicate(rows)), 3)
        self.assertFalse(papers.same_publication(left, right))

    def test_weak_metadata_does_not_merge_authors_or_long_year_gaps(self):
        records = [record("arxiv", arxiv="2401.34567"),
                   record("crossref", "10.1234/later", year=2026),
                   record("crossref", "10.1234/john", authors=["John Smith", "Wei Ma"]),
                   record("crossref", "10.1234/unknown", authors=[])]
        self.assertEqual(len(papers.deduplicate(records)), 4)

    def test_shared_explicit_arxiv_identity_does_not_override_divergent_doi_metadata(self):
        left = record("arxiv", "10.1234/one", arxiv="2401.34567v1")
        right = record("arxiv", "10.1234/other", arxiv="2401.34567v2")
        result = papers.deduplicate([left, right])
        self.assertEqual(len(result), 2)
        self.assertEqual([(row["doi"], row["arxiv_id"]) for row in result],
                         [(left["doi"], left["arxiv_id"]), (right["doi"], right["arxiv_id"])])
        self.assertFalse(papers.same_publication(left, right))


class PublicationIdentityConflictReviewTests(unittest.TestCase):
    def setUp(self):
        blocker = patch("urllib.request.OpenerDirector.open",
                        side_effect=AssertionError("Unexpected external request"))
        blocker.start()
        self.addCleanup(blocker.stop)

    def sourced(self, provider, *, doi=None, arxiv=None, pmcid=None, title="Battery thermal dynamics"):
        result = record(provider, doi, arxiv, title=title)
        result["pmcid"] = pmcid
        result["oa_locations"] = [{"url": "https://copies.example.org/" + provider,
                                    "provider": provider, "version": "submittedVersion"}]
        result["provenance"] = [{"provider": provider, "source_id": result["id"]}]
        return result

    def assert_separate(self, original, result):
        self.assertEqual(len(result), len(original))
        self.assertEqual(len({row["id"]: row for row in result}), len(original),
                         "Agent/RAG dictionaries must not overwrite distinct conflict candidates")
        sources = {row["provider"]: row for row in original}
        for row in result:
            self.assertIs(row.get("identity_conflict"), True)
            source = sources[row["provider"]]
            self.assertEqual((row["doi"], row.get("arxiv_id"), row.get("pmcid")),
                             (source["doi"], source.get("arxiv_id"), source.get("pmcid")))
            self.assertEqual(row["oa_locations"], source["oa_locations"])
            self.assertTrue(all(entry in row["provenance"] for entry in source["provenance"]))

    def test_shared_arxiv_with_conflicting_dois_keeps_separate_candidates(self):
        rows = [self.sourced("arxiv", doi="10.1234/one", arxiv="2401.34567v1"),
                self.sourced("openalex", doi="10.1234/other", arxiv="2401.34567v2")]
        frozen = copy.deepcopy(rows)
        for ordered in permutations(rows):
            with self.subTest(order=[row["provider"] for row in ordered]):
                result = papers.deduplicate(ordered)
                self.assert_separate(ordered, result)
                self.assertEqual([row["provider"] for row in result],
                                 [row["provider"] for row in ordered])
        self.assertFalse(papers.same_publication(*rows))
        self.assertEqual(rows, frozen)

    def test_shared_doi_with_conflicting_arxiv_ids_has_distinct_stable_candidate_ids(self):
        rows = [self.sourced("arxiv", doi="10.1234/one", arxiv="2401.34567v1"),
                self.sourced("openalex", doi="10.1234/one", arxiv="2401.45678v1")]
        self.assertEqual(rows[0]["id"], rows[1]["id"], "The source IDs collide by DOI")
        assigned = []
        for ordered in permutations(rows):
            with self.subTest(order=[row["provider"] for row in ordered]):
                result = papers.deduplicate(ordered)
                assigned.append({row["provider"]: row["id"] for row in result})
                self.assert_separate(ordered, result)
                repeated = papers.deduplicate(result)
                self.assertEqual([row["id"] for row in repeated], [row["id"] for row in result])
                self.assertEqual([row["provenance"] for row in repeated],
                                 [row["provenance"] for row in result])
        self.assertEqual(assigned[0], assigned[1])
        self.assertFalse(papers.same_publication(*rows))

    def test_transitive_identity_conflict_keeps_all_sources_in_every_order(self):
        rows = [self.sourced("crossref", doi="10.1234/one", arxiv="2401.34567"),
                self.sourced("arxiv", arxiv="2401.34567", pmcid="PMC12345"),
                self.sourced("europepmc", doi="10.1234/other", pmcid="PMC12345")]
        for ordered in permutations(rows):
            with self.subTest(order=[row["provider"] for row in ordered]):
                self.assert_separate(ordered, papers.deduplicate(ordered))

    def test_ambiguous_hard_bridge_cannot_be_reattached_by_matching_title(self):
        rows = [self.sourced("crossref", doi="10.1234/one", arxiv="2401.34567"),
                self.sourced("arxiv", arxiv="2401.34567", pmcid="PMC12345"),
                self.sourced("europepmc", doi="10.1234/other", pmcid="PMC12345",
                             title="A different publication title")]
        self.assert_separate(rows, papers.deduplicate(rows))

    def test_conflict_free_transitive_identifiers_still_merge_and_preserve_oa_links(self):
        rows = [self.sourced("crossref", doi="10.1234/one", arxiv="2401.34567"),
                self.sourced("arxiv", arxiv="2401.34567", pmcid="PMC12345"),
                self.sourced("europepmc", doi="10.1234/one", pmcid="PMC12345")]
        for ordered in permutations(rows):
            with self.subTest(order=[row["provider"] for row in ordered]):
                result = papers.deduplicate(ordered)
                self.assertEqual(len(result), 1)
                self.assertEqual(result[0]["doi"], "10.1234/one")
                self.assertEqual({item["url"] for item in result[0]["oa_locations"]},
                                 {row["oa_locations"][0]["url"] for row in rows})
                self.assertEqual({item["provider"] for item in result[0]["provenance"]},
                                 {row["provider"] for row in rows})

    def test_matching_doi_without_conflicting_other_identifiers_still_merges(self):
        first = record("crossref", "10.1234/one")
        second = record("arxiv", "10.1234/one", arxiv="2401.34567v2", title="Revised title")
        result = papers.deduplicate([first, second])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["id"], second["id"])
        self.assertEqual(result[0]["arxiv_id"], "2401.34567v2")
        self.assertTrue(papers.same_publication(first, second))

    def test_arxiv_versioned_doi_aliases_do_not_create_false_identity_conflicts(self):
        first = record("arxiv", "10.48550/arxiv.2401.34567v1", arxiv="2401.34567v1")
        second = record("arxiv", "10.48550/arxiv.2401.34567v2", arxiv="2401.34567v2",
                        title="Revised title")
        result = papers.deduplicate([first, second])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["arxiv_id"], "2401.34567v2")
        self.assertTrue(papers.same_publication(first, second))


if __name__ == "__main__":
    unittest.main()
