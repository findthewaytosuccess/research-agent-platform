"""Independent review regressions; only synthetic documents and mocked transports."""
import hashlib
from html import escape
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof import paper_access, paper_input, papers
from reproproof.agent import run_agent
from reproproof.library import LiteratureLibrary
from reproproof.rag import RagStore
from test_paper_access import pdf_bytes


TITLE = "Measurements of Thermal Conductivity in Synthetic Polymer Composites"
DOI = "10.1234/review-synthetic"
ARXIV = "2501.12345v1"
ABSTRACT = ("Thermal conductivity depends on the arrangement of synthetic polymer fillers. "
            "This abstract reports only the scope of the investigation.")
BODY_MARKER = "SYNTHETIC_REVIEW_BODY_MARKER"
BODY = (BODY_MARKER + " The controlled measurements compared polymer specimens at fixed "
        "temperatures and repeated the calibration before collecting thermal conductivity "
        "measurements. The independent observations are presented as synthetic results. ") * 5
BODY_FIELDS = ("raw_path", "raw_sha256", "acquired_url", "pages", "line_map", "extraction_note")


def publication(provider="arxiv", abstract=ABSTRACT):
    extra = {"arxiv_id": ARXIV} if provider == "arxiv" else {}
    return papers._paper(provider, TITLE, ["A Synthetic Researcher"], 2025, DOI,
                         "https://doi.org/" + DOI, abstract, **extra)


def html_document(*, title=None, doi=None, arxiv=None, heading=None, body=BODY,
                  extra_head="", outside_article=""):
    metadata = []
    for name, value in (("citation_title", title), ("citation_doi", doi),
                        ("citation_arxiv_id", arxiv)):
        if value is not None:
            metadata.append('<meta name="' + name + '" content="' + escape(value, quote=True) + '">')
    h1 = "<h1>" + escape(heading) + "</h1>" if heading is not None else ""
    return ("<html><head>" + "".join(metadata) + extra_head + "</head><body>" +
            outside_article + "<article>" + h1 + "<p>" + escape(body) +
            "</p></article></body></html>").encode()


def legacy_html(raw, *, extra=None, capture=None):
    def fetch(paper, dest):
        folder = Path(dest) / "synthetic-legacy"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "unverified-response.html"
        path.write_bytes(raw)
        parser = papers._PlainHTML(article_only=True)
        parser.feed(raw.decode())
        result = {**paper, "text": parser.text(), "access_level": "fulltext",
                  "raw_path": str(path), "raw_sha256": hashlib.sha256(raw).hexdigest(),
                  "acquired_url": "https://arxiv.org/html/" + ARXIV,
                  "requests": 1, "errors": []}
        result.update(extra or {})
        if capture is not None:
            capture.update(result)
        return result
    return fetch


def metadata_fetch(paper, dest):
    text = papers.plain_text(paper.get("abstract", ""))
    return {**paper, "text": text, "access_level": "abstract" if text else "metadata",
            "requests": 0, "errors": []}


def xml_document(*, license_value="CC BY", pmcid="PMC123"):
    license_xml = ("<permissions><license>" + escape(license_value) + "</license></permissions>"
                   if license_value is not None else "")
    return ("<article><front><article-meta><article-id pub-id-type='doi'>" + DOI +
            "</article-id><article-id pub-id-type='pmc'>" + pmcid +
            "</article-id><title-group><article-title>" + TITLE +
            "</article-title></title-group>" + license_xml +
            "</article-meta></front><body><sec><title>Results</title><p>" + BODY +
            "</p></sec></body></article>").encode()


def oa_location(url, version=None, license_value=None):
    return {"url": url, "format": "html", "provider": "openalex",
            "version": version, "license": license_value}


class PaperAccessReviewTests(unittest.TestCase):
    def setUp(self):
        # Any unexpected transport reaches a hard failure, rather than the internet.
        self.network = patch("urllib.request.OpenerDirector.open",
                             side_effect=AssertionError("unexpected real network request")).start()
        self.pdf = patch.object(paper_input, "_pdf", side_effect=papers.PaperError("HTTP 404")).start()
        self.lookup = patch("reproproof.scholarly_sources.lookup_open_access", return_value={
            "locations": [], "attempts": [{"provider": "openalex", "status": "no_open_access",
                                             "message": "Synthetic empty OA response."}]}).start()
        self.addCleanup(patch.stopall)

    def acquire(self, paper, dest, fetch):
        return paper_access.acquire_paper(paper, dest, legacy_fetch=fetch)

    def assert_evidence(self, result, *, accepted, fmt=None, abstract=ABSTRACT):
        self.assertEqual(result["access_level"], "fulltext" if accepted else ("abstract" if abstract else "metadata"))
        if accepted:
            self.assertEqual(result["acquisition"]["status"], "fulltext_acquired")
            self.assertEqual(result["acquisition"]["verified_format"], fmt)
            self.assertIn(BODY_MARKER, result["text"])
        else:
            self.assertEqual(result["acquisition"]["status"], "abstract_only" if abstract else "access_failed")
            self.assertIsNone(result["acquisition"]["verified_format"])
            self.assertEqual(result["text"], abstract)
            self.assertNotIn(BODY_MARKER, result["text"])
            self.assertTrue(any(item["status"] in {"identity_mismatch", "invalid_response"}
                                for item in result["acquisition"]["attempts"]))
        # The persisted, citable extracted source must have the same evidence level.
        self.assertEqual(Path(result["text_path"]).read_text(encoding="utf-8"), result["text"])
        self.assertEqual(result["content_sha256"], hashlib.sha256(result["text"].encode()).hexdigest())
        saved = json.loads((Path(result["text_path"]).parent / "metadata.json").read_text())
        self.assertEqual(saved["access_level"], result["access_level"])
        self.assertEqual(saved["acquisition"], result["acquisition"])

    def assert_no_body_fields(self, result):
        for key in BODY_FIELDS:
            self.assertFalse(result.get(key), (key, result.get(key)))
        self.assertIn(result.get("local_text_path"), (None, result["text_path"]))
        self.assertFalse(result.get("local_source_path"))

    def test_html_with_long_article_but_no_identity_is_rejected(self):
        for abstract in (ABSTRACT, ""):
            with self.subTest(abstract=bool(abstract)), TemporaryDirectory() as tmp:
                result = self.acquire(publication(abstract=abstract), tmp, legacy_html(html_document()))
                self.assert_evidence(result, accepted=False, abstract=abstract)

    def test_html_with_matching_identity_is_accepted(self):
        for identity in ({"doi": DOI}, {"arxiv": ARXIV}, {"title": TITLE}):
            with self.subTest(identity=identity), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp, legacy_html(html_document(**identity)))
                self.assert_evidence(result, accepted=True, fmt="html")
        self.pdf.assert_not_called()
        self.lookup.assert_not_called()

    def test_html_with_conflicting_doi_is_rejected_even_if_title_matches(self):
        raw = html_document(title=TITLE, doi="10.1234/different-paper", arxiv=ARXIV, heading=TITLE)
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, legacy_html(raw))
            self.assert_evidence(result, accepted=False)

    def test_html_matching_h1_without_citation_meta_is_handled(self):
        headings = (TITLE, "MEASUREMENTS—of thermal\nconductivity in synthetic polymer composites",
                    "  Measurements of Thermal Conductivity: in Synthetic Polymer Composites.  ")
        for heading in headings:
            with self.subTest(heading=heading), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp, legacy_html(html_document(heading=heading)))
                self.assert_evidence(result, accepted=True, fmt="html")
        self.pdf.assert_not_called()

    def test_html_login_or_error_page_cannot_be_fulltext(self):
        samples = (html_document(heading="Sign in to continue", body="Authentication required. " * 60),
                   html_document(body="Service temporarily unavailable. Please try again. " * 40),
                   b"<html><h1>Access denied</h1><nav>" + BODY.encode() + b"</nav></html>")
        for raw in samples:
            with self.subTest(prefix=raw[:80]), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp, legacy_html(raw))
                self.assert_evidence(result, accepted=False)

    def test_title_fallback_rejects_reordering_and_near_identical_other_title(self):
        other_titles = ("Synthetic Polymer Composites in Measurements of Thermal Conductivity",
                        TITLE.replace("Thermal", "Electrical"))
        for other in other_titles:
            with self.subTest(title=other), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp, legacy_html(html_document(heading=other)))
                self.assert_evidence(result, accepted=False)

    def test_title_fallback_requires_a_distinctive_title(self):
        for title in ("Study", "A Study"):
            with self.subTest(title=title), TemporaryDirectory() as tmp:
                paper = {**publication(), "title": title}
                result = self.acquire(paper, tmp, legacy_html(html_document(heading=title)))
                self.assert_evidence(result, accepted=False)

    def test_html_navigation_heading_is_not_publication_identity(self):
        raw = html_document(outside_article="<nav><h1>" + TITLE + "</h1></nav>")
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, legacy_html(raw))
            self.assert_evidence(result, accepted=False)

    def test_duplicate_citation_identifiers_cannot_hide_conflict(self):
        for name, wrong, correct in (("citation_doi", "10.1234/different-paper", DOI),
                                     ("citation_arxiv_id", "2501.99999v1", ARXIV)):
            head = (f'<meta name="{name}" content="{wrong}">' +
                    f'<meta name="{name}" content="{correct}">')
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp,
                                      legacy_html(html_document(title=TITLE, extra_head=head)))
                self.assert_evidence(result, accepted=False)

    def test_html_raw_digest_and_extracted_text_must_still_agree(self):
        raw = html_document(title=TITLE, doi=DOI)
        for override in ({"raw_sha256": "0" * 64}, {"text": BODY + " different extraction"}):
            with self.subTest(field=next(iter(override))), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp, legacy_html(raw, extra=override))
                self.assert_evidence(result, accepted=False)

    def test_html_explicit_arxiv_version_conflict_is_rejected(self):
        raw = html_document(title=TITLE, doi=DOI, arxiv=ARXIV.replace("v1", "v2"))
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, legacy_html(raw))
            self.assert_evidence(result, accepted=False)
            self.assert_no_body_fields(result)

    def test_pdf_explicit_arxiv_version_conflict_is_rejected(self):
        raw = pdf_bytes([TITLE, "arXiv:" + ARXIV.replace("v1", "v2"), ABSTRACT,
                         *([BODY_MARKER + " " + BODY[:110]] * 6)])
        self.pdf.side_effect = None
        self.pdf.return_value = raw
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, metadata_fetch)
            self.assert_evidence(result, accepted=False)
            self.assert_no_body_fields(result)
            self.assertFalse(list(Path(tmp).rglob("paper.pdf")))

    def test_html_hidden_heading_data_is_not_positive_identity(self):
        for tag in ("script", "style", "nav"):
            raw = ("<html><body><article><h1><" + tag + ">" + TITLE + "</" + tag +
                   "></h1><p>" + BODY + "</p></article></body></html>").encode()
            with self.subTest(tag=tag), TemporaryDirectory() as tmp:
                result = self.acquire(publication(), tmp, legacy_html(raw))
                self.assert_evidence(result, accepted=False)
                self.assert_no_body_fields(result)

    def test_xml_duplicate_identifiers_cannot_hide_conflict(self):
        paper = publication("europepmc")
        paper.update(pmcid="PMC123", is_open_access=True)
        for kind, wrong in (("doi", "10.1234/different-paper"), ("pmc", "PMC999")):
            raw = xml_document().replace(b"<article-meta>",
                ("<article-meta><article-id pub-id-type='" + kind + "'>" + wrong +
                 "</article-id>").encode(), 1)
            with self.subTest(kind=kind), TemporaryDirectory() as tmp, \
                    patch.object(papers, "_read_url", return_value=raw):
                result = self.acquire(paper, tmp, papers._fetch_provider_paper)
                self.assert_evidence(result, accepted=False)
                self.assert_no_body_fields(result)

    def test_downgrade_clears_unverified_body_fields(self):
        raw = html_document(title=TITLE, doi="10.1234/different-paper")
        captured = {}
        extra = {"pages": [{"page": 7, "text": BODY}],
                 "line_map": [{"page": 7, "line": 1, "text": BODY}],
                 "extraction_note": "This unverified mapping must not survive.",
                 "local_text_path": "unverified-extracted.txt", "local_source_path": "unverified-original.pdf",
                 "version": "publishedVersion", "license": "unverified-license"}
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, legacy_html(raw, extra=extra, capture=captured))
            self.assert_evidence(result, accepted=False)
            self.assert_no_body_fields(result)
            self.assertIsNone(result.get("version"))
            self.assertIsNone(result.get("license"))
            # Dropping a misleading reference must not delete the original file.
            self.assertEqual(Path(captured["raw_path"]).read_bytes(), raw)

    def test_failed_html_does_not_leave_citable_raw_path(self):
        raw = html_document(title=TITLE, doi="10.1234/different-paper")
        captured = {}
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, legacy_html(raw, capture=captured))
            self.assert_evidence(result, accepted=False)
            self.assert_no_body_fields(result)
            with RagStore(Path(tmp) / "rag.sqlite", embedding="lexical") as store:
                store.ingest([result])
                hits = store.search("thermal conductivity polymer")
                self.assertTrue(hits)
                self.assertTrue(all(h["access_level"] == "abstract" for h in hits))
                self.assertNotIn(captured["raw_path"], json.dumps(hits))
                self.assertNotIn(BODY_MARKER, json.dumps(hits))

    def test_pdf_parse_failure_preserves_abstract_without_page_mapping(self):
        self.pdf.side_effect = None
        self.pdf.return_value = b"%PDF-1.7\nsynthetic malformed objects"
        def stale_metadata(paper, dest):
            return {**metadata_fetch(paper, dest), "raw_path": "unverified-prior.pdf",
                    "raw_sha256": "1" * 64, "acquired_url": "https://arxiv.org/pdf/" + ARXIV,
                    "pages": [{"page": 1, "text": BODY}],
                    "line_map": [{"page": 1, "line": 1, "text": BODY}]}
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, stale_metadata)
            self.assert_evidence(result, accepted=False)
            self.assert_no_body_fields(result)

    def test_successful_fulltext_still_has_raw_digest_and_mapping(self):
        raw = pdf_bytes([TITLE, "arXiv:" + ARXIV, ABSTRACT, *([BODY_MARKER + " " + BODY[:110]] * 6)])
        self.pdf.side_effect = None
        self.pdf.return_value = raw
        with TemporaryDirectory() as tmp:
            result = self.acquire(publication(), tmp, metadata_fetch)
            self.assert_evidence(result, accepted=True, fmt="pdf")
            self.assertEqual(Path(result["raw_path"]).read_bytes(), raw)
            self.assertEqual(result["raw_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(result["acquired_url"], "https://arxiv.org/pdf/" + ARXIV)
            self.assertTrue(result["pages"])
            self.assertTrue(result["line_map"])
            self.assertEqual(result["line_map"][0]["page"], 1)
            with RagStore(Path(tmp) / "rag.sqlite", embedding="lexical") as store:
                store.ingest([result])
                hits = store.search("thermal conductivity polymer")
                self.assertTrue(hits)
                self.assertTrue(all(h["access_level"] == "fulltext" for h in hits))

    def test_metadata_and_rag_do_not_reference_rejected_body(self):
        raw = html_document(title=TITLE, doi="10.1234/different-paper")
        captured = {}
        intent = {"intent": "literature_review", "query": "thermal conductivity polymers",
                  "reason": "Synthetic review routing", "confidence": 0.99,
                  "model": "test-double", "model_calls": [], "classification_mode": "test_double"}
        with TemporaryDirectory() as tmp, \
                patch("reproproof.intent.classify_intent", return_value=intent), \
                patch.object(papers, "discover_papers", return_value={"papers": [publication()], "errors": [], "requests": 1}), \
                patch.object(papers, "_fetch_provider_paper", side_effect=legacy_html(raw, capture=captured)), \
                patch("reproproof.web_search.search_web", return_value={"status": "not_configured", "results": [], "errors": [], "requests": 0}):
            result = run_agent("Review thermal conductivity polymer evidence", Path(tmp), provider="offline",
                               intent_provider="offline", network=True, embedding="lexical", max_rounds=1)
            directory = Path(result["study_dir"])
            documents = json.loads((directory / "documents.json").read_text())
            self.assertEqual(len(documents), 1)
            doc = documents[0]
            self.assert_evidence(doc, accepted=False)
            self.assert_no_body_fields(doc)
            saved = json.loads((Path(doc["text_path"]).parent / "metadata.json").read_text())
            hits = json.loads((directory / "retrieval.json").read_text())
            self.assertTrue(hits)
            self.assertTrue(all(h["access_level"] == "abstract" for h in hits))
            for record in (documents, saved, hits):
                self.assertNotIn(captured["raw_path"], json.dumps(record))
                self.assertNotIn(BODY_MARKER, json.dumps(record))
            library = LiteratureLibrary(Path(tmp) / "separate-library.sqlite")
            pid = library.ingest(documents)["paper_ids"][0]
            record = library.get(pid)
            self.assertEqual(record["access_level"], "abstract")
            self.assertEqual(record["content_sha256"], doc["content_sha256"])
            self.assertNotIn(captured["raw_path"], json.dumps(record))
            report = Path(result["report"]).read_text(encoding="utf-8")
            self.assertNotIn(captured["raw_path"], report)
            self.assertNotIn(BODY_MARKER, report)

    def test_acquired_pmc_version_is_not_first_publisher_candidate_version(self):
        paper = publication("europepmc")
        paper.update(pmcid="PMC123", is_open_access=True, version="publishedVersion")
        paper["oa_locations"] = [oa_location("https://publisher.example/article", "publishedVersion"),
                                 oa_location(papers.PMC_ROOT + "PMC123/fullTextXML", "acceptedVersion")]
        with TemporaryDirectory() as tmp, patch.object(papers, "_read_url", return_value=xml_document()):
            result = self.acquire(paper, tmp, papers._fetch_provider_paper)
            self.assert_evidence(result, accepted=True, fmt="xml")
            self.assertEqual(result["version"], "acceptedVersion")
            self.assertEqual(result["acquired_url"], papers.PMC_ROOT + "PMC123/fullTextXML")

    def test_unknown_acquired_version_remains_unknown(self):
        paper = publication()
        paper["version"] = "publishedVersion"
        paper["oa_locations"] = [oa_location("https://publisher.example/article", "publishedVersion")]
        with TemporaryDirectory() as tmp:
            result = self.acquire(paper, tmp, legacy_html(html_document(title=TITLE)))
            self.assert_evidence(result, accepted=True, fmt="html")
            self.assertIsNone(result.get("version"))

    def test_license_belongs_to_actual_acquired_copy(self):
        paper = publication()
        paper["license"] = "Publisher-only license"
        paper["oa_locations"] = [oa_location("https://publisher.example/article", "publishedVersion", "Publisher-only license")]
        with TemporaryDirectory() as tmp:
            result = self.acquire(paper, tmp, legacy_html(html_document(title=TITLE)))
            self.assert_evidence(result, accepted=True, fmt="html")
            self.assertIsNone(result.get("license"))
        for license_value in (None, "CC BY"):
            paper = publication("openalex")
            paper["license"] = "Publisher-only license"
            paper["oa_locations"] = [oa_location("https://publisher.example/article", "publishedVersion", "Publisher-only license"),
                                     oa_location("https://pmc.ncbi.nlm.nih.gov/articles/PMC123/")]
            with self.subTest(xml_license=license_value), TemporaryDirectory() as tmp, \
                    patch.object(papers, "_read_url", return_value=xml_document(license_value=license_value)):
                result = self.acquire(paper, tmp, metadata_fetch)
                self.assert_evidence(result, accepted=True, fmt="xml")
                self.assertEqual(result.get("license"), license_value)


if __name__ == "__main__":
    unittest.main()
