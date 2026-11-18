import unittest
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

    def test_shared_explicit_arxiv_identity_overrides_divergent_doi_metadata(self):
        left = record("arxiv", "10.1234/one", arxiv="2401.34567v1")
        right = record("arxiv", "10.1234/other", arxiv="2401.34567v2")
        self.assertEqual(len(papers.deduplicate([left, right])), 1)


if __name__ == "__main__":
    unittest.main()
