import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.library import LiteratureLibrary, LibraryError, documents_from_paths, organize_documents


def paper(**changes):
    value = {"id": "source-one", "title": "Thermal Transport in Composites", "authors": ["A. Researcher"],
             "year": 2024, "doi": "10.1234/THERMAL", "url": "https://doi.org/10.1234/THERMAL",
             "provider": "crossref", "access_level": "metadata", "abstract": "", "license": None}
    value.update(changes)
    return value


class LibraryTests(unittest.TestCase):
    def test_doi_dedup_upgrades_evidence_and_preserves_annotations(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); library = LiteratureLibrary(root / "library.sqlite")
            first = library.ingest([paper()], "材料")
            pid = first["paper_ids"][0]
            library.update(pid, tags=["导热", "review"], notes="需要核对样本独立性", reading_status="reading")
            body = "Experimental protocol\nIndependent thermal measurements at fixed temperature."
            upgraded = paper(id="another-provider-id", doi="https://doi.org/10.1234/thermal", provider="europepmc",
                             access_level="fulltext", text=body, content_sha256=hashlib.sha256(body.encode()).hexdigest())
            second = library.ingest([upgraded], "复现项目")
            self.assertEqual(second["paper_ids"], [pid])
            self.assertEqual(second["updated"], 1)
            library.ingest([paper()], "材料")
            saved = LiteratureLibrary(root / "library.sqlite").get(pid)
            self.assertEqual(saved["access_level"], "fulltext")
            self.assertEqual(saved["notes"], "需要核对样本独立性")
            self.assertEqual(saved["reading_status"], "reading")
            self.assertEqual(set(saved["collections"]), {"材料", "复现项目"})
            self.assertEqual(Path(saved["text_path"]).read_text(encoding="utf-8"), body)
            self.assertTrue(saved["public"])
            self.assertFalse(saved["publication_metadata_verified"])
            self.assertEqual(len(library.list()), 1)

    def test_arxiv_versions_and_title_year_link_without_merging_conflicting_dois(self):
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            first = paper(doi=None, arxiv_id="1412.6980v1", title="Adam: A Method for Stochastic Optimization", year=2014, provider="arxiv")
            pid = library.ingest([first])["paper_ids"][0]
            again = {**first, "arxiv_id": "https://arxiv.org/abs/1412.6980v9", "id": "new-version"}
            self.assertEqual(library.ingest([again])["paper_ids"], [pid])
            published = {**first, "doi": "10.1234/adam", "arxiv_id": None, "provider": "crossref"}
            self.assertEqual(library.ingest([published])["paper_ids"], [pid])
            conflict = {**published, "doi": "10.1234/different-article"}
            self.assertNotEqual(library.ingest([conflict])["paper_ids"], [pid])
            self.assertEqual(len(library.list()), 2)

    def test_filters_update_and_sql_input_is_literal(self):
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            pids = library.ingest([paper(), paper(id="two", title="Control Systems", doi="10.1234/control")], "项目A")["paper_ids"]
            saved = library.update(pids[0], tags=["优先复现", "优先复现"], reading_status="reviewed", notes="按组比较", collection="项目B")
            self.assertEqual(saved["tags"], ["优先复现"])
            self.assertEqual(len(library.list(collection="项目A")), 2)
            self.assertEqual(len(library.list(collection="项目B", query="thermal", tag="优先复现")), 1)
            self.assertEqual(library.list(query="%' OR 1=1 --"), [])
            self.assertEqual(library.list(collection="' OR 1=1 --"), [])
            self.assertEqual(len(library.list()), 2)
            with self.assertRaises(TypeError):
                library.update(pids[0], doi="10.1234/overwrite")

    def test_local_filename_is_not_publication_metadata_and_private_body_stays_private(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "2024-famous-paper.md"
            a.write_text("Local experimental observations\nNo author or publication record supplied.", encoding="utf-8")
            bibliography = root / "bibliography.md"
            bibliography.write_text("# Crossref 题录检索\n材料类型：出版元数据；正文尚未获取。", encoding="utf-8")
            local = documents_from_paths([a, bibliography])
            self.assertIsNone(local[0]["year"])
            self.assertFalse(local[0]["public"])
            self.assertEqual(local[1]["access_level"], "metadata")
            library = LiteratureLibrary(root / "library.sqlite")
            rows = library.ingest(local)["records"]
            self.assertEqual(rows[0]["metadata_origin"], "local_document")
            self.assertFalse(rows[0]["publication_metadata_verified"])
            private = paper(provider="local_file", access_level="fulltext", text="Private original laboratory manuscript", public=False)
            pid = library.ingest([private])["paper_ids"][0]
            library.ingest([paper()])
            self.assertFalse(library.get(pid)["public"])
            self.assertEqual(library.get(pid)["access_level"], "fulltext")

    def test_same_local_display_name_does_not_merge_different_contents(self):
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            p1 = paper(title="report.md", provider="local_file", doi=None, year=None, text="Different source one", access_level="fulltext")
            p2 = {**p1, "text": "Different source two"}
            result = library.ingest([p1, p2])
            self.assertEqual(result["added"], 2)

    def test_local_bom_text_is_frozen_as_exact_hashable_extracted_text(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "note.md"
            source.write_bytes(b"\xef\xbb\xbfMethod\r\nObservations\r\n")
            library = LiteratureLibrary(root / "library.sqlite")
            record = library.ingest(documents_from_paths([source]))["records"][0]
            frozen = Path(record["text_path"]).read_bytes()
            self.assertEqual(hashlib.sha256(frozen).hexdigest(), record["content_sha256"])
            self.assertNotEqual(Path(record["text_path"]), source)
            self.assertEqual(record["provenance"][0]["original_source_path"], str(source))

    def test_exports_escape_bibtex_markdown_and_spreadsheet_formulas(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); library = LiteratureLibrary(root / "library.sqlite")
            r = library.ingest([paper(title="<script>alert(1)</script> {A&B}_%#", year=None, authors=[])])
            library.update(r["paper_ids"][0], notes="=WEBSERVICE(\"https://outside.invalid\") | [click](javascript:alert(1))")
            exported = library.export(root)
            second = library.export(root)
            self.assertNotEqual(exported["export_dir"], second["export_dir"])
            self.assertTrue(all(Path(exported[k]).is_file() for k in ("bibtex", "markdown", "csv", "json")))
            bib = Path(exported["bibtex"]).read_text(encoding="utf-8")
            self.assertIn(r"\{A\&B\}\_\%\#", bib)
            self.assertNotIn("year =", bib)
            self.assertNotIn("author =", bib)
            markdown = Path(exported["markdown"]).read_text(encoding="utf-8")
            self.assertNotIn("<script>", markdown)
            self.assertIn("&lt;script&gt;", markdown)
            self.assertNotIn("[click](javascript:", markdown)
            with Path(exported["csv"]).open(encoding="utf-8-sig", newline="") as stream:
                row = next(csv.DictReader(stream))
            self.assertTrue(row["notes"].startswith("'="))

    def test_invalid_batch_is_atomic_and_unsupported_metadata_rejected(self):
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            for change in ({"sql": "DROP TABLE papers"}, {"year": True}, {"access_level": []},
                           {"reading_status": []}, {"public": "true"}, {"url": "javascript:alert(1)"},
                           {"doi": "not-a-doi"}, {"text": "abc", "content_sha256": "0" * 64}):
                with self.subTest(change=change), self.assertRaises(LibraryError):
                    library.ingest([paper(), paper(**change)])
                self.assertEqual(library.list(), [])
            with self.assertRaises(LibraryError):
                library.get("' OR 1=1 --")
            pid = library.ingest([paper()])["paper_ids"][0]
            for values in ({"tags": ["ok", 1]}, {"reading_status": "verified"}, {"notes": "x" * 20001}):
                with self.assertRaises(LibraryError):
                    library.update(pid, **values)

    def test_organize_existing_downloaded_json_and_reopen(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "documents.json"
            source.write_text(json.dumps([paper(access_level="abstract", abstract="An explicit abstract from a source.")]), encoding="utf-8")
            result = organize_documents(source, root / "library.sqlite", root / "exports", "导热综述")
            self.assertEqual(result["status"], "organized")
            self.assertEqual(result["scientific_status"], "not_evaluated")
            self.assertEqual(result["exports"]["count"], 1)
            self.assertTrue(Path(result["report"]).is_file())
            self.assertEqual(LiteratureLibrary(root / "library.sqlite").list()[0]["collection"], "导热综述")


if __name__ == "__main__":
    unittest.main()
