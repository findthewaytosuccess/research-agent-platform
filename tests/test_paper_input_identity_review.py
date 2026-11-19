"""Synthetic PDF identity regressions; no network or external model is permitted."""
import hashlib
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof import paper_access, paper_input, papers
from reproproof.agent import run_agent
from reproproof.library import LiteratureLibrary
from reproproof.rag import RagStore
from test_paper_access import (TITLE, DOI, ARXIV, ABSTRACT, BODY, atom_bytes,
                               metadata_fetch, pdf_bytes, publication)


OTHER_TITLE = "Independent Observations of Stellar Rotation Periods"
REJECTED_MARKER = "UNRELATED_STELLAR_BODY"
OTHER_BODY = REJECTED_MARKER + " The stellar observations concern a different publication. " * 12
EMPTY_OA = {"locations": [], "attempts": []}
INTENT = {"intent": "literature_review", "query": "synthetic material conductivity",
          "reason": "Synthetic routing", "confidence": 0.99, "model": "test-double",
          "model_calls": [], "classification_mode": "test_double"}
BODY_FIELDS = ("raw_path", "raw_sha256", "acquired_url", "fulltext_url", "pages",
               "line_map", "version", "license")


def multipage_pdf(*page_lines):
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    for lines in page_lines:
        writer.add_page(PdfReader(io.BytesIO(pdf_bytes(lines))).pages[0])
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class PaperInputIdentityReviewTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {"REPROPROOF_GRAPH_BACKEND": "sqlite",
                                "HF_HUB_OFFLINE": "1"}, clear=True).start()
        self.network = patch("urllib.request.OpenerDirector.open",
                             side_effect=AssertionError("Unexpected external HTTP")).start()
        self.metadata = patch.object(paper_input, "_read_url", return_value=atom_bytes()).start()
        self.pdf = patch.object(paper_input, "_pdf", return_value=pdf_bytes()).start()
        patch("reproproof.scholarly_sources.lookup_open_access", return_value=EMPTY_OA).start()

    def explicit(self, dest, reference=None):
        return paper_input.resolve_reference(reference or "arxiv:" + ARXIV, dest)

    def automatic(self, dest):
        return paper_access.acquire_paper(publication(doi=DOI), dest, legacy_fetch=metadata_fetch)

    def assert_rejected(self, raw, route):
        self.pdf.return_value = raw
        with TemporaryDirectory() as tmp:
            if route == "explicit":
                with self.assertRaises(papers.PaperError) as failure:
                    self.explicit(Path(tmp))
                self.assertEqual(failure.exception.status, "identity_mismatch")
                self.assertFalse(list(Path(tmp).rglob("metadata.json")))
                self.assertFalse(list(Path(tmp).rglob("source.txt")))
            else:
                result = self.automatic(Path(tmp))
                self.assertEqual(result["access_level"], "abstract")
                self.assertEqual(result["acquisition"]["status"], "abstract_only")
                self.assertIsNone(result["acquisition"]["verified_format"])
                self.assertEqual(result["text"], ABSTRACT)
                self.assertTrue(any(a["status"] == "identity_mismatch"
                                    for a in result["acquisition"]["attempts"]))
                for field in BODY_FIELDS:
                    self.assertFalse(result.get(field), field)
            self.assertFalse(list(Path(tmp).rglob("paper.pdf")))

    def assert_success(self, result, raw):
        self.assertEqual(result["access_level"], "fulltext")
        self.assertEqual(result.get("acquisition", {}).get("status"), "fulltext_acquired")
        self.assertEqual(result.get("acquisition", {}).get("verified_format"), "pdf")
        self.assertEqual(Path(result["raw_path"]).read_bytes(), raw)
        self.assertEqual(result["raw_sha256"], hashlib.sha256(raw).hexdigest())
        source = Path(result["text_path"]).read_text(encoding="utf-8")
        self.assertEqual(source, result["text"])
        self.assertEqual(result["content_sha256"], hashlib.sha256(source.encode()).hexdigest())
        text, pages, mapping = paper_input.pdf_text(raw)
        self.assertEqual((result["text"], result["pages"], result["line_map"]), (text, pages, mapping))
        self.assertEqual(result["acquired_url"], "https://arxiv.org/pdf/" + ARXIV)
        saved = json.loads((Path(result["text_path"]).parent / "metadata.json").read_text())
        self.assertEqual(saved["acquisition"], result["acquisition"])
        self.assertEqual(saved["raw_sha256"], result["raw_sha256"])

    def test_explicit_metadata_id_and_requested_version_are_checked_before_download(self):
        for returned in ("2501.99999v1", ARXIV.replace("v1", "v2"), ARXIV[:-2]):
            with self.subTest(returned=returned), TemporaryDirectory() as tmp:
                self.metadata.return_value = atom_bytes().replace(ARXIV.encode(), returned.encode())
                self.pdf.reset_mock()
                with self.assertRaises(papers.PaperError) as failure:
                    self.explicit(Path(tmp))
                self.assertEqual(failure.exception.status, "identity_mismatch")
                self.pdf.assert_not_called()
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_reference_list_identifiers_do_not_identify_an_unrelated_pdf(self):
        raw = multipage_pdf([OTHER_TITLE, "Abstract", OTHER_BODY],
                            ["References", "[1] " + TITLE, "DOI: " + DOI, "arXiv:" + ARXIV])
        for route in ("explicit", "automatic"):
            with self.subTest(route=route):
                self.assert_rejected(raw, route)

    def test_arxiv_doi_alias_cannot_conflict_with_resolved_metadata_identity(self):
        for alias in ("10.48550/arxiv.2501.99999", "10.48550/arxiv.2501.12345v2"):
            with self.subTest(alias=alias), TemporaryDirectory() as tmp:
                self.metadata.return_value = atom_bytes(doi=alias)
                self.pdf.reset_mock()
                with self.assertRaises(papers.PaperError) as failure:
                    self.explicit(Path(tmp))
                self.assertEqual(failure.exception.status, "identity_mismatch")
                self.pdf.assert_not_called()
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_target_doi_in_first_page_body_is_insufficient(self):
        raw = pdf_bytes([OTHER_TITLE, "Abstract", OTHER_BODY, "Related work cites " + DOI])
        for route in ("explicit", "automatic"):
            with self.subTest(route=route):
                self.assert_rejected(raw, route)

    def test_primary_pdf_identifier_and_version_conflicts_are_rejected(self):
        for identifier in ("arXiv:2501.99999v1", "arXiv:" + ARXIV.replace("v1", "v2"),
                           "DOI: 10.1234/unrelated-paper"):
            raw = pdf_bytes([TITLE, identifier, "Abstract", BODY])
            for route in ("explicit", "automatic"):
                with self.subTest(identifier=identifier, route=route):
                    self.assert_rejected(raw, route)

    def test_matching_primary_id_cannot_override_another_primary_title(self):
        raw = pdf_bytes([OTHER_TITLE, "arXiv:" + ARXIV, "DOI: " + DOI, "Abstract", OTHER_BODY])
        for route in ("explicit", "automatic"):
            with self.subTest(route=route):
                self.assert_rejected(raw, route)

    def test_first_page_arxiv_watermark_conflicts_after_abstract_are_rejected(self):
        for identifier in ("2501.99999v1", ARXIV.replace("v1", "v2")):
            raw = pdf_bytes([TITLE, "Abstract", BODY, "arXiv:" + identifier + " [cs.LG] 1 Jan 2025"])
            for route in ("explicit", "automatic"):
                with self.subTest(identifier=identifier, route=route):
                    self.assert_rejected(raw, route)

    def test_roman_section_headings_end_primary_identifier_evidence(self):
        raw = pdf_bytes([TITLE, "I. INTRODUCTION", BODY, "DOI: 10.1234/cited-work"])
        self.pdf.return_value = raw
        for route in (self.explicit, self.automatic):
            with self.subTest(route=route.__name__), TemporaryDirectory() as tmp:
                self.assert_success(route(Path(tmp)), raw)

    def test_strict_arxiv_stamp_after_references_still_checks_requested_version(self):
        raw = pdf_bytes([TITLE, "Abstract", BODY, "References", "[1] A cited publication.",
                         "arXiv:" + ARXIV.replace("v1", "v2") + " [cs.LG] 1 Jan 2025"])
        for route in ("explicit", "automatic"):
            with self.subTest(route=route):
                self.assert_rejected(raw, route)

    def test_valid_title_without_printed_arxiv_id_remains_supported(self):
        for title_lines in ([TITLE], ["SYNTHETIC MATERIAL:", "Conductivity Study"]):
            raw = pdf_bytes([*title_lines, "Abstract", BODY])
            self.pdf.return_value = raw
            for route in (self.explicit, self.automatic):
                with self.subTest(title=title_lines, route=route.__name__), TemporaryDirectory() as tmp:
                    self.assert_success(route(Path(tmp)), raw)

    def test_iclr_running_header_precedes_verified_primary_title(self):
        raw = pdf_bytes(["Published as a conference paper at ICLR 2018", TITLE,
                         "arXiv:" + ARXIV, "Abstract", BODY])
        self.pdf.return_value = raw
        for route in (self.explicit, self.automatic):
            with self.subTest(route=route.__name__), TemporaryDirectory() as tmp:
                self.assert_success(route(Path(tmp)), raw)

    def test_iclr_header_cannot_hide_a_wrong_title_or_identifier(self):
        header = "Published as a conference paper at ICLR 2018"
        openings = ([header, OTHER_TITLE, "arXiv:" + ARXIV],
                    [header, TITLE, "arXiv:2501.99999v1"],
                    [OTHER_TITLE, header, TITLE, "arXiv:" + ARXIV],
                    [header + " - sign in", TITLE, "arXiv:" + ARXIV])
        for opening in openings:
            raw = pdf_bytes([*opening, "Abstract", BODY])
            for route in ("explicit", "automatic"):
                with self.subTest(opening=opening, route=route):
                    self.assert_rejected(raw, route)

    def test_valid_primary_id_without_a_title_block_remains_supported(self):
        raw = pdf_bytes(["arXiv:" + ARXIV, "Abstract", BODY])
        self.pdf.return_value = raw
        for route in (self.explicit, self.automatic):
            with self.subTest(route=route.__name__), TemporaryDirectory() as tmp:
                self.assert_success(route(Path(tmp)), raw)

    def test_other_publications_in_references_are_not_primary_identity_conflicts(self):
        raw = multipage_pdf([TITLE, "Abstract", BODY],
                            ["References", OTHER_TITLE, "arXiv:2501.99999v1", "DOI: 10.1234/other"])
        self.pdf.return_value = raw
        for route in (self.explicit, self.automatic):
            with self.subTest(route=route.__name__), TemporaryDirectory() as tmp:
                self.assert_success(route(Path(tmp)), raw)

    def test_unversioned_reference_pins_the_version_resolved_in_metadata(self):
        with TemporaryDirectory() as tmp:
            result = self.explicit(Path(tmp), "arxiv:" + ARXIV[:-2])
            self.pdf.assert_called_once_with("https://arxiv.org/pdf/" + ARXIV)
            self.assertEqual(result["arxiv_id"], ARXIV)
            self.assert_success(result, self.pdf.return_value)

    def test_explicit_parse_failure_publishes_no_citable_snapshot(self):
        for raw in (b"<html>Sign in</html>", b"%PDF-1.4\nmalformed", pdf_bytes([])):
            with self.subTest(raw=raw[:12]), TemporaryDirectory() as tmp:
                self.pdf.return_value = raw
                with self.assertRaises(papers.PaperError):
                    self.explicit(Path(tmp))
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_successful_explicit_pdf_keeps_hash_mapping_and_unknown_copy_labels(self):
        raw = multipage_pdf([TITLE, "arXiv:" + ARXIV, "Abstract", BODY], ["Results", BODY])
        self.pdf.return_value = raw
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.explicit(root / "acquisition")
            self.assert_success(result, raw)
            self.assertIsNone(result.get("version"))
            self.assertIsNone(result.get("license"))
            self.assertIs(result["public"], True)
            self.assertEqual(result["requests"], 2)
            library = LiteratureLibrary(root / "library.sqlite")
            pid = library.ingest([result])["paper_ids"][0]
            selected = library.get(pid)
            self.assertEqual(selected["raw_sha256"], result["raw_sha256"])
            self.assertEqual(selected["content_sha256"], result["content_sha256"])
            self.assertEqual(selected["acquisition"]["verified_format"], "pdf")
            with RagStore(root / "rag.sqlite", embedding="lexical") as store:
                store.ingest([result])
                hits = store.search("synthetic samples controlled conditions")
                self.assertTrue(hits)
                self.assertTrue(all(h["access_level"] == "fulltext" for h in hits))
            with patch("reproproof.intent.classify_intent", return_value=INTENT):
                report = run_agent("Review synthetic samples and controlled conditions", root / "agent",
                                   provider="offline", intent_provider="offline", network=True,
                                   embedding="lexical", max_rounds=1, source_scope="selected",
                                   paper_refs=["arxiv:" + ARXIV])
            self.assertEqual(report["scientific_status"], "pending_verification")
            documents = json.loads((Path(report["study_dir"]) / "documents.json").read_text())
            self.assertEqual(documents[0]["access_level"], "fulltext")
            self.assertEqual(documents[0]["raw_sha256"], result["raw_sha256"])

    def test_automatic_wrong_pdf_cannot_pollute_documents_library_rag_or_report(self):
        raw = pdf_bytes([OTHER_TITLE, "Abstract", OTHER_BODY, "References", "DOI: " + DOI])
        self.pdf.return_value = raw
        selected = publication(doi=DOI, abstract="Synthetic material conductivity is described only in this available abstract.")
        with TemporaryDirectory() as tmp, \
                patch("reproproof.intent.classify_intent", return_value=INTENT), \
                patch.object(papers, "discover_papers", return_value={"papers": [selected], "errors": [], "requests": 1}), \
                patch.object(papers, "_fetch_provider_paper", side_effect=metadata_fetch), \
                patch("reproproof.web_search.search_web", return_value={"status": "not_configured", "results": [], "errors": [], "requests": 0}):
            result = run_agent("Review synthetic material conductivity", Path(tmp), provider="offline",
                               intent_provider="offline", network=True, embedding="lexical", max_rounds=1)
            folder = Path(result["study_dir"])
            documents = json.loads((folder / "documents.json").read_text())
            self.assertEqual(len(documents), 1)
            document = documents[0]
            self.assertEqual(document["access_level"], "abstract")
            self.assertEqual(document["acquisition"]["status"], "abstract_only")
            self.assertIsNone(document["acquisition"]["verified_format"])
            self.assertEqual(document["text"], selected["abstract"])
            for field in BODY_FIELDS:
                self.assertFalse(document.get(field), field)
            hits = json.loads((folder / "retrieval.json").read_text())
            self.assertTrue(hits)
            self.assertTrue(all(h["access_level"] == "abstract" for h in hits))
            library = LiteratureLibrary(Path(tmp) / "checked-library.sqlite")
            pid = library.ingest(documents)["paper_ids"][0]
            for value in (documents, hits, library.get(pid), Path(result["report"]).read_text()):
                self.assertNotIn(REJECTED_MARKER, json.dumps(value))
            self.assertFalse(list(folder.rglob("paper.pdf")))

    def test_explicit_wrong_pdf_stops_before_agent_publishes_documents(self):
        self.pdf.return_value = pdf_bytes([OTHER_TITLE, "Abstract", OTHER_BODY])
        with TemporaryDirectory() as tmp, patch("reproproof.intent.classify_intent", return_value=INTENT):
            result = run_agent("Review the selected paper", Path(tmp), provider="offline",
                               intent_provider="offline", network=True, embedding="lexical", max_rounds=1,
                               source_scope="selected", paper_refs=["arxiv:" + ARXIV])
            folder = Path(result["study_dir"])
            self.assertFalse((folder / "documents.json").exists())
            self.assertFalse(list(folder.rglob("paper.pdf")))
            self.assertFalse(list(folder.rglob("source.txt")))
            self.assertNotIn(REJECTED_MARKER, Path(result["report"]).read_text())


if __name__ == "__main__":
    unittest.main()
