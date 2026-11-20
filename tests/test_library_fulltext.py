import base64
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from reproproof import paper_access, paper_input, papers
from reproproof.agent import run_agent
from reproproof.library import LibraryError, LiteratureLibrary
from reproproof.web import WorkbenchServer
from test_paper_access import ARXIV, BODY, DOI, TITLE, atom_bytes, metadata_fetch, pdf_bytes, publication


class LibraryFulltextTests(unittest.TestCase):
    def test_repository_locations_fetch_only_the_canonical_pdf(self):
        cases = [
            ("https://proceedings.mlr.press/v70/guo17a.html", "https://proceedings.mlr.press/v70/guo17a/guo17a.pdf"),
            ("https://aclanthology.org/N19-1423/", "https://aclanthology.org/N19-1423.pdf"),
            ("https://zenodo.org/records/123/files/paper.pdf?download=1", "https://zenodo.org/records/123/files/paper.pdf"),
        ]
        for landing, expected in cases:
            with self.subTest(url=landing), TemporaryDirectory() as tmp:
                paper = publication("crossref", DOI)
                paper["oa_locations"] = [{"url": landing}]
                with patch.object(paper_input, "_read_pdf_bytes", return_value=pdf_bytes()) as fetch:
                    result = paper_access.acquire_paper(paper, Path(tmp), legacy_fetch=metadata_fetch)
                fetch.assert_called_once_with(expected)
                self.assertEqual(result["raw_sha256"], hashlib.sha256(pdf_bytes()).hexdigest())
                self.assertEqual(result["acquired_url"], expected)
                self.assertEqual(result["access_level"], "fulltext")
        for url in ("https://zenodo.org/records/123", "https://zenodo.org/records/123/files/data.zip",
                    "https://aclanthology.org/people/", "https://proceedings.mlr.press/v70/guo17a/supplement.pdf"):
            self.assertIsNone(paper_access._repository_location(url))

    def test_crossref_link_alone_does_not_establish_fulltext(self):
        item = {"title": [TITLE], "DOI": DOI, "resource": {"primary": {"URL": "https://aclanthology.org/N19-1423/"}},
                "link": [{"URL": "https://example.org/article.pdf"}]}
        paper = papers.parse_crossref({"message": {"items": [item]}})[0]
        self.assertEqual(paper["access_level"], "metadata")
        self.assertEqual([x["url"] for x in paper["oa_locations"]], ["https://aclanthology.org/N19-1423.pdf"])

    def test_conference_header_never_overrides_a_different_title(self):
        headers = ["Published as a conference paper at ICLR 2018"]
        for title, accepted in [(TITLE, True), ("A Different Paper With Its Own Results", False)]:
            raw = pdf_bytes([*headers, title, "Abstract", TITLE, BODY])
            args = (publication("crossref", DOI), *paper_input.pdf_text(raw))
            if accepted:
                paper_access._check_pdf_content(*args)
            else:
                with self.assertRaises(papers.PaperError):
                    paper_access._check_pdf_content(*args)

    def test_acl_citation_and_page_number_may_precede_the_primary_title(self):
        def check(printed_title):
            lines = ["Proceedings of a Synthetic Conference, pages 21–24",
                     "May 2020. © 2020 Association for Computational Linguistics",
                     "21", printed_title, "Abstract", TITLE, BODY]
            pages = [{"page": 1, "text": "\n".join(lines)}]
            text = "\n".join(f"[P1:L{i}] {line}" for i, line in enumerate(lines, 1))
            mapping = [{"line": i, "page": 1, "page_line": i, "label": f"P1:L{i}"} for i in range(1, len(lines) + 1)]
            paper_access._check_pdf_content(publication("crossref", DOI), text, pages, mapping)
        check(TITLE)
        with self.assertRaises(papers.PaperError):
            check("A Different Primary Publication")

    def test_missing_arxiv_copy_preserves_only_the_verified_record_for_organizing(self):
        def transport(url):
            if "export.arxiv.org/api/query" in url:
                return atom_bytes()
            raise papers.PaperError("unavailable")
        with TemporaryDirectory() as tmp, patch.object(paper_input, "_read_url", side_effect=transport), \
                patch.object(papers, "_read_url", side_effect=transport), \
                patch.object(paper_input, "_pdf", side_effect=papers.PaperError("unavailable")), \
                patch("reproproof.scholarly_sources.lookup_open_access", return_value={"locations": [], "attempts": []}):
            result = paper_input.resolve_reference("arxiv:" + ARXIV, Path(tmp), for_library=True)
            self.assertEqual(result["title"], TITLE)
            self.assertNotEqual(result["access_level"], "fulltext")
            self.assertFalse(result.get("raw_path"))
            self.assertIn("institutional", {x["kind"] for x in result["access_options"]})

    def test_private_pdf_upgrades_one_record_and_survives_repeat_import(self):
        with TemporaryDirectory() as tmp:
            lib = LiteratureLibrary(Path(tmp) / "library.sqlite")
            paper = publication("crossref", DOI)
            pid = lib.ingest([paper], "Topic")["paper_ids"][0]
            lib.update(pid, notes="Preserve this note", tags=["read"], collection="Second")
            with self.assertRaises(LibraryError):
                lib.attach_pdf(pid, pdf_bytes(["Different Paper Title", "Abstract", TITLE, BODY]))
            self.assertFalse((Path(tmp) / "private-uploads").exists())
            with ThreadPoolExecutor(2) as pool:
                rows = list(pool.map(lambda _: lib.attach_pdf(pid, pdf_bytes()), range(2)))
            self.assertEqual([r["id"] for r in rows], [pid, pid])
            lib.ingest([paper], "Topic")
            row = lib.get(pid)
            self.assertFalse(row["public"])
            self.assertEqual(row["doi"], DOI)
            self.assertEqual(row["notes"], "Preserve this note")
            self.assertEqual(row["tags"], ["read"])
            self.assertEqual(set(row["collections"]), {"Topic", "Second"})
            self.assertEqual(row["acquisition"]["route"], "user_supplied_pdf")
            self.assertIn("[P1:L1]", Path(row["local_text_path"]).read_text(encoding="utf-8"))
            self.assertEqual(len(lib.list()), 1)
            self.assertEqual(lib.download_fulltext(pid), (TITLE, "pdf", pdf_bytes()))
            Path(row["raw_path"]).write_bytes(b"changed")
            with self.assertRaises(LibraryError):
                lib.download_fulltext(pid)
            with self.assertRaises(LibraryError):
                lib.attach_pdf(pid, pdf_bytes())

    def test_text_download_accepts_legacy_line_endings_and_rejects_changed_content(self):
        with TemporaryDirectory() as tmp:
            lib = LiteratureLibrary(Path(tmp) / "library.sqlite")
            content = "First line\nSecond line"
            paper = {**publication("crossref", DOI), "access_level": "fulltext", "text": content}
            pid = lib.ingest([paper], "Topic")["paper_ids"][0]
            path = Path(lib.get(pid)["local_text_path"])
            path.write_bytes(content.replace("\n", "\r\n").encode())
            self.assertEqual(lib.download_fulltext(pid), (TITLE, "txt", content.encode()))
            path.write_bytes(b"Changed text")
            with self.assertRaises(LibraryError):
                lib.download_fulltext(pid)

    def test_explicit_batch_keeps_resolved_identifiers_and_reports_the_unavailable_one(self):
        def resolve(ref, dest, network, *, for_library):
            self.assertTrue(for_library)
            if ref == "arxiv:" + ARXIV:
                return publication()
            raise papers.PaperError("The requested identifier could not be resolved")
        with TemporaryDirectory() as tmp, patch.object(paper_input, "resolve_reference", side_effect=resolve):
            for query, failures in [(ARXIV, 0), ("arxiv:" + ARXIV + " " + DOI, 1)]:
                result = run_agent("整理文献：" + query, out=Path(tmp), provider="offline", network=True,
                                   embedding="lexical", collection="Topic")
                self.assertEqual(len(result["organized"]["ingest"]["paper_ids"]), 1)
                self.assertEqual(sum(e["node"] == "acquire_explicit" for e in result["errors"]), failures)

    def test_labeled_topic_reaches_search_and_keeps_partial_availability(self):
        topic = "统计图 reproducibility"
        def discover(query, limit):
            self.assertEqual(query, topic)
            return {"papers": [publication("crossref", DOI)], "errors": [], "status": "ok"}
        with TemporaryDirectory() as tmp, patch.object(papers, "discover_papers", side_effect=discover), \
                patch("reproproof.web_search.search_web", return_value={"status":"not_configured","results":[]}), \
                patch.object(papers, "fetch_paper", side_effect=metadata_fetch):
            out = Path(tmp)
            result = run_agent("整理文献：" + topic, out=out, provider="offline", network=True,
                               embedding="lexical", collection="Topic", paper_limit=3)
            self.assertEqual(result["organized"]["ingest"]["added"], 1)
            self.assertEqual(LiteratureLibrary(out / "library.sqlite").list("Topic")[0]["access_level"], "abstract")

    def test_web_archive_then_upload_and_download_in_the_same_record(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            server = WorkbenchServer(Path(__file__).resolve().parents[1], root, 0, auth_required=False)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://localhost:{server.server_port}"
            def request(path, data=None):
                encoded = None if data is None else json.dumps(data).encode()
                return urlopen(Request(base + path, data=encoded, headers={"Content-Type":"application/json","Origin":base}), timeout=8)
            def call(path, data=None):
                with request(path, data) as response:
                    return json.load(response)
            try:
                chat_id = call("/api/chats", {"title": "trial"})["id"]
                other = call("/api/chats", {"title": "other"})["id"]
                folder = root / "trial"
                folder.mkdir()
                (folder / "documents.json").write_text(json.dumps([publication("crossref", DOI)]), encoding="utf-8")
                server.chat_store.append(chat_id, "assistant", "done", job_id="sample", status="completed",
                                         artifacts=[{"name":"documents.json","url":"/artifacts/trial/documents.json"}])
                payload = {"chat_id": chat_id, "job_id": "sample", "collection": "test"}
                with self.assertRaises(HTTPError):
                    call("/api/library/save-research", {**payload, "chat_id": other})
                self.assertEqual(call("/api/library/save-research", payload)["added"], 1)
                self.assertEqual(call("/api/library/save-research", payload)["unchanged"], 1)
                paper = call("/api/library?collection=test")["papers"][0]
                target = "/api/library/fulltext/" + paper["id"]
                with self.assertRaises(HTTPError):
                    call(target)
                self.assertTrue(any(x["kind"] == "institutional" for x in paper["access_options"]))
                call("/api/library/attach-pdf", {"paper_id":paper["id"],"content":base64.b64encode(pdf_bytes()).decode()})
                with request(target) as response:
                    self.assertIn("attachment", response.headers["Content-Disposition"])
                    self.assertEqual(response.read(), pdf_bytes())
                record = server.library.get(paper["id"])
                with self.assertRaises(HTTPError):
                    call("/artifacts/" + Path(record["local_text_path"]).relative_to(root).as_posix())
                with self.assertRaises(HTTPError):
                    call("/api/jobs", {"mode":"agent","question":"阅读所选论文","provider":"deepseek","sources":[],
                                       "cases":[],"max_actions":1,"max_experiments":0,"paper_refs":["library:" + paper["id"]]})
            finally:
                server.shutdown(); thread.join(); server.server_close()
