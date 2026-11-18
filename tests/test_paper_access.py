"""Synthetic documents only; all network boundaries are replaced by test doubles."""
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from reproproof import paper_access, paper_input, papers


TITLE = "Synthetic Material Conductivity Study"
DOI = "10.1234/synthetic"
ARXIV = "2501.12345v1"
ABSTRACT = "A short available abstract."
BODY = "We measured synthetic samples under controlled conditions and report the observed temperature dependent results. " * 6


def publication(provider="arxiv", doi=None, abstract=ABSTRACT):
    extra = {"arxiv_id": ARXIV} if provider == "arxiv" else {}
    return papers._paper(provider, TITLE, ["Ada Example"], 2025, doi,
                         "https://arxiv.org/abs/" + ARXIV if provider == "arxiv" else "https://doi.org/" + (doi or DOI),
                         abstract, **extra)


def metadata_fetch(paper, dest):
    text = papers.plain_text(paper.get("abstract", ""))
    return {**paper, "text": text, "access_level": "abstract" if text else "metadata",
            "raw_path": None, "raw_sha256": None, "requests": 0,
            "errors": ["Full text was not acquired; evidence is limited to " + ("abstract" if text else "metadata") + "."]}


def failed_fetch(message):
    def fetch(paper, dest):
        result = metadata_fetch(paper, dest)
        result["errors"].insert(0, message)
        result["requests"] = 1
        return result
    return fetch


def html_fetch(paper, dest):
    folder = Path(dest) / "legacy"
    folder.mkdir(parents=True, exist_ok=True)
    raw = ("<html><nav>Menu</nav><article><h1>" + paper["title"] + "</h1><p>" + BODY + "</p></article></html>").encode()
    path = folder / "article.html"
    path.write_bytes(raw)
    parser = papers._PlainHTML(article_only=True)
    parser.feed(raw.decode())
    return {**paper, "text": parser.text(), "access_level": "fulltext", "raw_path": str(path),
            "raw_sha256": hashlib.sha256(raw).hexdigest(), "requests": 1, "errors": [],
            "acquired_url": "https://arxiv.org/html/" + paper["arxiv_id"]}


def pdf_bytes(lines=None):
    """A minimal valid text PDF with calculated byte offsets, not a magic-only stub."""
    if lines is None:
        lines = [TITLE, "arXiv:" + ARXIV, ABSTRACT, *([BODY[:110]] * 6)]
    escaped = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in lines]
    stream = ("BT /F1 11 Tf 50 740 Td\n" + "\n0 -14 Td\n".join("(" + line + ") Tj" for line in escaped) + "\nET").encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"]
    raw, offsets = b"%PDF-1.4\n", [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(raw))
        raw += str(index).encode() + b" 0 obj\n" + obj + b"\nendobj\n"
    xref = len(raw)
    raw += b"xref\n0 6\n0000000000 65535 f \n"
    raw += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:])
    return raw + b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n"


def xml_bytes(doi=DOI, pmcid="PMC123"):
    return ("<article><front><article-meta><article-id pub-id-type='doi'>" + doi + "</article-id>"
            "<article-id pub-id-type='pmc'>" + pmcid + "</article-id><title-group><article-title>" + TITLE +
            "</article-title></title-group><permissions><license>CC BY</license></permissions></article-meta></front>"
            "<body><sec><title>Results</title><p>" + BODY + "</p></sec></body></article>").encode()


def atom_bytes(doi=DOI):
    return ("<feed xmlns='http://www.w3.org/2005/Atom' xmlns:arxiv='http://arxiv.org/schemas/atom'><entry>"
            "<id>https://arxiv.org/abs/" + ARXIV + "</id><title>" + TITLE + "</title>"
            "<published>2025-01-01</published><summary>" + ABSTRACT + "</summary>"
            "<author><name>Ada Example</name></author><arxiv:doi>" + doi + "</arxiv:doi></entry></feed>").encode()


def oa_response(*urls):
    return {"locations": [{"url": u, "format": "pdf", "provider": "openalex", "version": "submittedVersion", "license": None} for u in urls],
            "attempts": [{"provider": "openalex", "status": "candidates_found" if urls else "no_open_access", "message": "Synthetic lookup."}]}


class PaperAccessTests(unittest.TestCase):
    def setUp(self):
        self.http = patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("unexpected real network request")).start()
        self.pdf = patch.object(paper_input, "_pdf", side_effect=papers.PaperError("HTTP 404")).start()
        self.lookup = patch("reproproof.scholarly_sources.lookup_open_access", return_value=oa_response()).start()
        self.addCleanup(patch.stopall)

    def acquire(self, paper, folder, legacy=metadata_fetch):
        return paper_access.acquire_paper(paper, folder, legacy_fetch=legacy)

    def test_existing_html_is_validated_and_does_not_trigger_more_network(self):
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(), temp, html_fetch)
            self.assertEqual(result["acquisition"]["status"], "fulltext_acquired")
            self.assertEqual(result["acquisition"]["verified_format"], "html")
            self.assertTrue(result["public"])
            self.assertEqual(Path(result["text_path"]).read_text(), result["text"])
        self.pdf.assert_not_called()
        self.lookup.assert_not_called()

    def test_pdf_fallback_uses_real_parser_and_persists_page_hash_provenance(self):
        raw = pdf_bytes()
        self.pdf.side_effect = None
        self.pdf.return_value = raw
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(), temp, failed_fetch("HTTP 404"))
            self.assertEqual(result["acquisition"]["route"], "arxiv_pdf")
            self.assertEqual(result["access_level"], "fulltext")
            self.assertEqual(Path(result["raw_path"]).read_bytes(), raw)
            self.assertEqual(result["raw_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(result["content_sha256"], hashlib.sha256(result["text"].encode()).hexdigest())
            self.assertEqual(result["line_map"][0]["page"], 1)
            self.assertIn("[P1:L1]", result["text"])
            self.assertEqual(result["pages"][0]["page"], 1)
            metadata = json.loads((Path(result["text_path"]).parent / "metadata.json").read_text())
            self.assertEqual(metadata["acquisition"]["verified_format"], "pdf")
            self.assertFalse(any(e.startswith("Full text was not acquired") for e in result["errors"]))
        self.pdf.assert_called_once_with("https://arxiv.org/pdf/" + ARXIV)

    def test_error_html_malformed_and_textless_pdfs_do_not_replace_abstract(self):
        self.pdf.side_effect = None
        for raw in (b"<html>Please sign in</html>", b"%PDF-1.4\nnot a valid file", pdf_bytes([])):
            with self.subTest(prefix=raw[:20]), TemporaryDirectory() as temp:
                self.pdf.return_value = raw
                result = self.acquire(publication(), temp)
                self.assertEqual(result["text"], ABSTRACT)
                self.assertEqual(result["access_level"], "abstract")
                self.assertIsNone(result["acquisition"]["verified_format"])
                self.assertFalse(list(Path(temp).rglob("paper.pdf")))

    def test_encrypted_pdf_is_not_reported_as_readable(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("synthetic-password")
        stream = io.BytesIO()
        writer.write(stream)
        self.pdf.side_effect = None
        self.pdf.return_value = stream.getvalue()
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(), temp)
        self.assertEqual(result["acquisition"]["status"], "abstract_only")
        self.assertTrue(any("unencrypted" in a["message"] for a in result["acquisition"]["attempts"]))

    def test_wrong_pdf_identity_and_abstract_only_pdf_are_rejected(self):
        self.pdf.side_effect = None
        for lines in ([TITLE, "arXiv:2501.99999v1", BODY], [TITLE, "arXiv:" + ARXIV, ABSTRACT]):
            with self.subTest(lines=lines[:2]), TemporaryDirectory() as temp:
                self.pdf.return_value = pdf_bytes(lines)
                result = self.acquire(publication(), temp)
                self.assertEqual(result["access_level"], "abstract")
                self.assertIsNone(result["acquisition"]["verified_format"])

    def test_429_preserves_reason_without_immediate_same_host_retry(self):
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(), temp, failed_fetch("Public source returned HTTP 429"))
        self.pdf.assert_not_called()
        self.assertEqual(result["acquisition"]["attempts"][0]["status"], "rate_limited")
        self.assertEqual(result["acquisition"]["attempts"][0]["http_status"], 429)
        self.assertEqual(result["acquisition"]["status"], "abstract_only")

    def test_no_readable_evidence_and_failure_is_not_an_empty_success(self):
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(abstract=""), temp, failed_fetch("HTTP 403"))
        self.assertEqual(result["acquisition"]["status"], "access_failed")
        self.assertEqual(result["access_level"], "metadata")
        self.assertEqual(result["text"], "")
        self.assertIn("尚未检查", result["acquisition"]["reason"])

    def test_manual_routes_are_canonical_and_not_institutional_entitlement_claims(self):
        paper = publication("crossref", DOI)
        options = paper_access.build_access_options(paper, [{"url": "https://publisher.example/article?token=private#session"},
                                                           {"url": "http://127.0.0.1/private"}])
        scholar = next(o for o in options if o["kind"] == "scholar")
        self.assertEqual(parse_qs(urlsplit(scholar["url"]).query)["q"], [DOI])
        self.assertTrue(any(o["url"] == "https://doi.org/" + DOI for o in options))
        institution = [o for o in options if o["kind"] == "institutional"]
        self.assertEqual({o["url"] for o in institution}, {paper_access.XJTU_WEBVPN, paper_access.XJTU_DATABASES})
        self.assertTrue(all(o["requires_auth"] for o in institution))
        self.assertNotIn("private", json.dumps(options))
        title_option = paper_access.build_access_options(publication())[0]
        self.assertEqual(parse_qs(urlsplit(title_option["url"]).query)["q"], ['"' + TITLE + '"'])

    def test_unsupported_oa_hosts_only_create_manual_candidates(self):
        self.lookup.return_value = oa_response("https://publisher.example/paper.pdf", "https://arxiv.org.evil.example/pdf/2501.12345")
        legacy = Mock(side_effect=metadata_fetch)
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url") as read:
            result = self.acquire(publication("crossref", DOI, abstract=""), temp, legacy)
        self.assertEqual(result["acquisition"]["status"], "metadata_only")
        self.assertEqual(result["access_level"], "metadata")
        self.assertEqual(len([o for o in result["access_options"] if o["kind"] == "open_access"]), 2)
        read.assert_not_called()
        self.pdf.assert_not_called()
        self.assertEqual(legacy.call_count, 1)

    def test_oa_pmc_uses_reviewed_endpoint_and_keeps_original_metadata(self):
        self.lookup.return_value = oa_response("https://pmc.ncbi.nlm.nih.gov/articles/PMC123/pdf/paper.pdf")
        paper = publication("crossref", DOI)
        paper["provenance"] = [{"provider": "crossref", "source_id": paper["id"]}]
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=xml_bytes()) as read:
            result = self.acquire(paper, temp)
            self.assertEqual(result["id"], paper["id"])
            self.assertEqual(result["provider"], "crossref")
            self.assertEqual(result["provenance"], paper["provenance"])
            self.assertEqual(result["doi"], DOI)
            self.assertEqual(result["acquisition"]["verified_format"], "xml")
            self.assertEqual(result["pmcid"], "PMC123")
            self.assertEqual(result["license"], "CC BY")
            self.assertTrue(result["public"])
            self.assertEqual(Path(result["raw_path"]).read_bytes(), xml_bytes())
        read.assert_called_once_with(papers.PMC_ROOT + "PMC123/fullTextXML")

    def test_conflicting_pmc_doi_or_identifier_is_rejected_before_snapshot(self):
        self.lookup.return_value = oa_response("https://europepmc.org/articles/PMC123")
        for raw in (xml_bytes(doi="10.1234/unrelated"), xml_bytes(pmcid="PMC999")):
            with self.subTest(raw=raw[:110]), TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=raw):
                result = self.acquire(publication("openalex", DOI), temp)
                self.assertEqual(result["access_level"], "abstract")
                self.assertTrue(any(a["status"] == "identity_mismatch" for a in result["acquisition"]["attempts"]))
                self.assertFalse(list(Path(temp).rglob("article.xml")))

    def test_oa_arxiv_metadata_match_then_pdf_fallback(self):
        self.lookup.return_value = oa_response("http://arxiv.org/pdf/" + ARXIV + ".pdf")
        self.pdf.side_effect = None
        self.pdf.return_value = pdf_bytes()
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=atom_bytes()) as read:
            result = self.acquire(publication("crossref", DOI), temp)
            self.assertEqual(result["acquisition"]["route"], "open_access_arxiv_pdf")
            self.assertEqual(result["arxiv_id"], ARXIV)
            self.assertEqual(result["provider"], "crossref")
            self.assertEqual(result["doi"], DOI)
            self.assertEqual(result["pages"][0]["page"], 1)
        self.assertEqual(read.call_count, 1)
        self.pdf.assert_called_once()

    def test_wrong_arxiv_metadata_does_not_download_candidate(self):
        self.lookup.return_value = oa_response("https://arxiv.org/abs/" + ARXIV)
        legacy = Mock(side_effect=metadata_fetch)
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=atom_bytes("10.1234/unrelated")):
            result = self.acquire(publication("crossref", DOI), temp, legacy)
        self.assertEqual(result["access_level"], "abstract")
        self.assertTrue(any(a["status"] == "identity_mismatch" for a in result["acquisition"]["attempts"]))
        self.pdf.assert_not_called()
        self.assertEqual(legacy.call_count, 1)

    def test_candidate_and_repository_attempts_are_bounded(self):
        self.lookup.return_value = oa_response(*["https://pmc.ncbi.nlm.nih.gov/articles/PMC" + str(i) + "/" for i in range(10, 20)])
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=xml_bytes(doi="10.1234/unrelated")) as read:
            result = self.acquire(publication("crossref", DOI), temp)
        self.assertEqual(read.call_count, paper_access.MAX_REPOSITORY_FETCHES)
        self.assertEqual(len([o for o in result["access_options"] if o["kind"] == "open_access"]), paper_access.MAX_LOCATIONS)
        self.assertTrue(any(a["status"] == "candidate_limit" for a in result["acquisition"]["attempts"]))

    def test_success_label_and_http_200_error_body_are_insufficient(self):
        def bad_fetch(paper, dest):
            result = html_fetch(paper, dest)
            raw = ("<html><h1>Please sign in</h1><nav>" + BODY + "</nav></html>").encode()
            Path(result["raw_path"]).write_bytes(raw)
            result.update(raw_sha256=hashlib.sha256(raw).hexdigest(), text="Please sign in " + BODY)
            return result
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(), temp, bad_fetch)
        self.assertEqual(result["access_level"], "abstract")
        self.assertEqual(result["text"], ABSTRACT)
        self.assertIsNone(result["acquisition"]["verified_format"])

    def test_long_abstract_without_html_body_is_not_fulltext(self):
        def abstract_fetch(paper, dest):
            result = html_fetch(paper, dest)
            raw = ("<article><h1>" + TITLE + "</h1><p>" + paper["abstract"] + "</p></article>").encode()
            Path(result["raw_path"]).write_bytes(raw)
            parser = papers._PlainHTML(article_only=True)
            parser.feed(raw.decode())
            result.update(raw_sha256=hashlib.sha256(raw).hexdigest(), text=parser.text())
            return result
        with TemporaryDirectory() as temp:
            result = self.acquire(publication(abstract=BODY), temp, abstract_fetch)
        self.assertEqual(result["access_level"], "abstract")
        self.assertEqual(result["text"], papers.plain_text(BODY))
        self.assertIsNone(result["acquisition"]["verified_format"])

    def test_pmc_empty_body_cannot_be_substituted_by_long_front_abstract(self):
        self.lookup.return_value = oa_response("https://pmc.ncbi.nlm.nih.gov/articles/PMC123/")
        raw = xml_bytes().replace(("<p>" + BODY + "</p>").encode(), b"").replace(
            b"</article-meta>", ("<abstract>" + BODY + "</abstract></article-meta>").encode())
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=raw):
            result = self.acquire(publication("crossref", DOI), temp)
            self.assertEqual(result["access_level"], "abstract")
            self.assertFalse(list(Path(temp).rglob("article.xml")))
        self.assertIsNone(result["acquisition"]["verified_format"])

    def test_lookup_failure_does_not_discard_abstract_or_infer_library_access(self):
        self.lookup.side_effect = papers.PaperError("HTTP 429")
        with TemporaryDirectory() as temp:
            result = self.acquire(publication("crossref", DOI), temp)
        self.assertEqual(result["acquisition"]["status"], "abstract_only")
        self.assertEqual(result["text"], ABSTRACT)
        self.assertTrue(any(a.get("http_status") == 429 for a in result["acquisition"]["attempts"]))
        self.assertTrue(all(o["requires_auth"] for o in result["access_options"] if o["kind"] == "institutional"))


    def test_generic_paper_error_status_does_not_hide_http_or_connection_classification(self):
        exc = papers.PaperError("Public source returned HTTP 429")
        exc.status = "access_failed"
        exc.http_status = None
        failure = paper_access._failure("arxiv", exc)
        self.assertEqual(failure["status"], "rate_limited")
        self.assertEqual(failure["http_status"], 429)
        connection = papers.PaperError("Public source connection failed or timed out")
        connection.status = "access_failed"
        self.assertEqual(paper_access._failure("arxiv", connection)["status"], "connection_error")
        explicit = papers.PaperError("A provider-specific authentication requirement")
        explicit.status = "auth_required"
        self.assertEqual(paper_access._failure("openalex", explicit)["status"], "auth_required")

    def test_manual_oa_links_keep_safe_queries_and_reject_http_or_sensitive_tokens(self):
        urls = ("https://publisher.example/article?id=123&version=accepted",
                "https://publisher.example/article?id=123&token=private",
                "http://publisher.example/article?id=123")
        options = paper_access.build_access_options(publication("crossref", DOI), [{"url": url} for url in urls])
        oa = [o["url"] for o in options if o["kind"] == "open_access"]
        self.assertEqual(oa, [urls[0]])
        self.assertTrue(all(urlsplit(o["url"]).scheme == "https" for o in options))

    def test_discovery_oa_candidates_skip_lookup_and_preserve_acquired_version(self):
        paper = publication("openalex", DOI)
        paper["oa_locations"] = [{"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123/",
                                  "provider": "openalex", "format": "html",
                                  "version": "acceptedVersion", "license": None}]
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=xml_bytes()) as read:
            result = self.acquire(paper, temp)
        self.lookup.assert_not_called()
        read.assert_called_once_with(papers.PMC_ROOT + "PMC123/fullTextXML")
        self.assertEqual(result["acquisition"]["status"], "fulltext_acquired")
        self.assertEqual(result["version"], "acceptedVersion")
        self.assertEqual(result["provider"], "openalex")
        self.assertEqual(result["oa_locations"], paper["oa_locations"])

    def test_empty_discovery_locations_use_doi_lookup(self):
        paper = publication("openalex", DOI)
        paper["oa_locations"] = []
        with TemporaryDirectory() as temp:
            result = self.acquire(paper, temp)
        self.lookup.assert_called_once_with(DOI)
        self.assertEqual(result["acquisition"]["status"], "abstract_only")

    def test_discovery_candidates_share_the_same_location_and_repository_limits(self):
        paper = publication("openalex", DOI)
        paper["oa_locations"] = oa_response(*[
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC" + str(i) + "/" for i in range(20, 30)
        ])["locations"]
        with TemporaryDirectory() as temp, patch.object(papers, "_read_url", return_value=xml_bytes()) as read:
            result = self.acquire(paper, temp)
        self.lookup.assert_called_once_with(DOI)
        self.assertEqual(result["requests"], paper_access.MAX_REPOSITORY_FETCHES + 1)
        self.assertEqual(read.call_count, paper_access.MAX_REPOSITORY_FETCHES)
        self.assertEqual(len([o for o in result["access_options"] if o["kind"] == "open_access"]), paper_access.MAX_LOCATIONS)
        self.assertTrue(any(a["status"] == "candidate_limit" for a in result["acquisition"]["attempts"]))


if __name__ == "__main__":
    unittest.main()
