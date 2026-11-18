"""Regression checks for selected-copy provenance; all inputs are synthetic."""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from reproproof.library import LibraryError, LiteratureLibrary


TITLE = "Synthetic polymer conductivity with aligned filler"
DOI = "10.1234/provenance-review"


def publication(**changes):
    paper = {
        "id": "synthetic-provenance-review", "title": TITLE,
        "authors": ["A. Example"], "year": 2025, "doi": DOI,
        "url": "https://doi.org/" + DOI, "provider": "openalex",
        "access_level": "abstract", "abstract": "A synthetic abstract.",
        "public": True,
    }
    paper.update(changes)
    return paper


def verified_copy(root, *, name="first", version=None, license=None, public=True):
    raw = ("<article><body>Verified synthetic copy " + name + "</body></article>").encode()
    raw_path = root / (name + ".xml")
    raw_path.write_bytes(raw)
    return publication(
        provider="europepmc", access_level="fulltext",
        text="Verified synthetic full text from copy " + name + ".",
        version=version, license=license, public=public,
        url="https://europepmc.org/articles/PMC123/",
        raw_path=str(raw_path), raw_sha256=hashlib.sha256(raw).hexdigest(),
        acquired_url="https://www.ebi.ac.uk/europepmc/webservices/rest/PMC123/fullTextXML",
        acquisition={"status": "fulltext_acquired", "route": "public_repository",
                     "verified_format": "xml", "attempts": []},
    )


def legacy_nonfulltext(library, root, level):
    """Simulate a schema-v1 JSON row written before copy-field normalization."""
    text = "The original synthetic abstract." if level == "abstract" else ""
    snapshot = root / "legacy-source.txt"
    snapshot.write_text(text, encoding="utf-8")
    paper = publication(access_level=level, abstract=text, text=text,
                        local_text_path=str(snapshot), public=False)
    pid = library.ingest([paper])["paper_ids"][0]
    rejected = root / "legacy-rejected.html"
    rejected.write_text("<article>Unverified historical response.</article>", encoding="utf-8")
    with sqlite3.connect(library.path) as db:
        row = db.execute("SELECT data_json FROM papers WHERE id=?", (pid,)).fetchone()
        data = json.loads(row[0])
        stale = {"version": "publishedVersion", "license": "unverified-publisher-license",
                 "raw_path": str(rejected), "raw_sha256": hashlib.sha256(rejected.read_bytes()).hexdigest(),
                 "acquired_url": "https://arxiv.org/html/2501.12345",
                 "fulltext_url": "https://arxiv.org/html/2501.12345",
                 "pages": [{"page": 1, "text": "Unverified historical response."}],
                 "line_map": [{"line": 1, "page": 1}], "page_map": [{"page": 1}],
                 "extraction_note": "Historical extraction is not verification."}
        data.update(stale)
        data["provenance"][0].update(stale)
        raw_json = json.dumps(data, ensure_ascii=False)
        db.execute("UPDATE papers SET data_json=? WHERE id=?", (raw_json, pid))
    return pid, data, raw_json, tuple(stale)


class ResourceProvenanceReviewTests(unittest.TestCase):
    def test_legacy_nonfulltext_read_hides_copy_claims_without_rewriting_database(self):
        for level in ("abstract", "metadata"):
            with self.subTest(level=level), TemporaryDirectory() as tmp:
                root = Path(tmp)
                library = LiteratureLibrary(root / "library.sqlite")
                pid, legacy, raw_json, stale_fields = legacy_nonfulltext(library, root, level)
                exported = library.export(root / "export")
                records = [library.get(pid), library.list()[0],
                           json.loads(Path(exported["json"]).read_text())["records"][0]]
                for record in records:
                    for field in stale_fields:
                        self.assertIsNone(record.get(field), field)
                    self.assertEqual(record["access_level"], level)
                    self.assertEqual(record["content_sha256"], legacy["content_sha256"])
                    self.assertEqual(record["local_text_path"], legacy["local_text_path"])
                    self.assertEqual(record["provenance"], legacy["provenance"])
                    self.assertFalse(record["public"])
                with sqlite3.connect(library.path) as db:
                    self.assertEqual(db.execute("SELECT data_json FROM papers WHERE id=?", (pid,)).fetchone()[0], raw_json)
                    self.assertEqual(db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0], "1")
                self.assertTrue(Path(legacy["raw_path"]).is_file())
                self.assertEqual(hashlib.sha256(Path(legacy["local_text_path"]).read_bytes()).hexdigest(),
                                 legacy["content_sha256"])

    def test_legacy_nonfulltext_merge_cleans_copy_claims_without_changing_evidence(self):
        for level in ("abstract", "metadata"):
            with self.subTest(level=level), TemporaryDirectory() as tmp:
                root = Path(tmp)
                library = LiteratureLibrary(root / "library.sqlite")
                pid, legacy, _, stale_fields = legacy_nonfulltext(library, root, level)
                weak = publication(access_level=level,
                                   abstract="Later synthetic abstract." if level == "abstract" else "")
                library.ingest([weak])
                with sqlite3.connect(library.path) as db:
                    stored = json.loads(db.execute("SELECT data_json FROM papers WHERE id=?", (pid,)).fetchone()[0])
                for field in stale_fields:
                    self.assertIsNone(stored.get(field), field)
                self.assertEqual(stored["access_level"], level)
                self.assertEqual(stored["content_sha256"], legacy["content_sha256"])
                self.assertEqual(stored["local_text_path"], legacy["local_text_path"])
                self.assertEqual(stored["provenance"][:len(legacy["provenance"])], legacy["provenance"])
                self.assertEqual(len(stored["provenance"]), len(legacy["provenance"]) + 1)
                self.assertFalse(stored["public"])
                self.assertTrue(Path(legacy["raw_path"]).is_file())
                self.assertEqual(hashlib.sha256(Path(stored["local_text_path"]).read_bytes()).hexdigest(),
                                 stored["content_sha256"])

    def test_discovery_library_does_not_claim_copy_version_or_license(self):
        with TemporaryDirectory() as tmp:
            library = LiteratureLibrary(Path(tmp) / "library.sqlite")
            candidate = {"url": "https://publisher.example.org/article", "format": "html",
                         "provider": "openalex", "version": "publishedVersion",
                         "license": "publisher-copy-license"}
            paper = publication(version="publishedVersion", license="publisher-copy-license",
                                oa_locations=[candidate])
            record = library.ingest([paper])["records"][0]
            self.assertEqual(record["access_level"], "abstract")
            self.assertIsNone(record.get("version"))
            self.assertIsNone(record.get("license"))
            self.assertEqual(record["oa_locations"], [candidate])
            self.assertIsNone(record["provenance"][0].get("version"))

    def test_library_merge_preserves_selected_body_version_and_hash(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            first = publication(version="publishedVersion", license="publisher-copy-license")
            pid = library.ingest([first])["paper_ids"][0]
            prior = copy.deepcopy(library.get(pid)["provenance"])
            selected = verified_copy(root, version="acceptedVersion", license=None)
            library.ingest([selected])
            record = library.get(pid)
            self.assertEqual(record["access_level"], "fulltext")
            self.assertEqual(record["version"], "acceptedVersion")
            self.assertIsNone(record["license"])
            self.assertEqual(record["provider"], "europepmc")
            self.assertEqual(record["url"], selected["url"])
            self.assertEqual(record.get("acquired_url"), selected["acquired_url"])
            self.assertEqual(record.get("raw_path"), selected["raw_path"])
            self.assertEqual(record.get("raw_sha256"), selected["raw_sha256"])
            self.assertEqual(record["acquisition"], selected["acquisition"])
            digest = hashlib.sha256(selected["text"].encode()).hexdigest()
            self.assertEqual(record["content_sha256"], digest)
            self.assertEqual(hashlib.sha256(Path(record["text_path"]).read_bytes()).hexdigest(), digest)
            self.assertEqual(record["provenance"][:len(prior)], prior)
            evidence = next(p for p in record["provenance"] if p["content_sha256"] == digest)
            self.assertEqual(evidence["version"], "acceptedVersion")
            self.assertEqual(evidence.get("raw_sha256"), selected["raw_sha256"])
            self.assertEqual(evidence.get("acquired_url"), selected["acquired_url"])
            self.assertIsNone(evidence["license"])

    def test_weaker_reingestion_does_not_corrupt_verified_provenance(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            selected = verified_copy(root, public=False)
            pid = library.ingest([selected])["paper_ids"][0]
            before = copy.deepcopy(library.get(pid))
            weak = publication(version="publishedVersion", license="other-copy-license",
                               acquisition={"status": "abstract_only", "attempts": []}, public=True)
            library.ingest([weak])
            after = library.get(pid)
            for key in ("access_level", "provider", "url", "text_path", "content_sha256",
                        "version", "license", "acquisition", "public", "raw_path",
                        "raw_sha256", "acquired_url"):
                self.assertEqual(after.get(key), before.get(key), key)
            self.assertFalse(after["public"])
            self.assertEqual(after["provenance"][:len(before["provenance"])], before["provenance"])
            self.assertEqual(Path(after["text_path"]).read_text(), selected["text"])
            self.assertEqual(len(after["provenance"]), len(before["provenance"]) + 1)

    def test_unselected_fulltext_copy_cannot_fill_unknown_version_or_license(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            selected = verified_copy(root)
            pid = library.ingest([selected])["paper_ids"][0]
            before = copy.deepcopy(library.get(pid))
            other = verified_copy(root, name="second", version="publishedVersion",
                                  license="different-copy-license")
            library.ingest([other])
            after = library.get(pid)
            self.assertEqual(after["content_sha256"], before["content_sha256"])
            self.assertEqual(Path(after["text_path"]).read_text(), selected["text"])
            self.assertIsNone(after.get("version"))
            self.assertIsNone(after.get("license"))
            self.assertEqual(after.get("raw_sha256"), before.get("raw_sha256"))
            self.assertEqual(after["provenance"][0], before["provenance"][0])
            self.assertEqual(after["provenance"][-1]["version"], "publishedVersion")

    def test_selected_copy_fields_survive_reopen_and_json_export(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            selected = verified_copy(root, version="acceptedVersion", license="CC BY")
            library = LiteratureLibrary(root / "library.sqlite")
            pid = library.ingest([selected])["paper_ids"][0]
            record = LiteratureLibrary(root / "library.sqlite").get(pid)
            exported = library.export(root / "export")
            archived = json.loads(Path(exported["json"]).read_text())["records"][0]
            for key in ("raw_path", "raw_sha256", "acquired_url", "version", "license"):
                self.assertEqual(record.get(key), selected[key], key)
                self.assertEqual(archived.get(key), selected[key], key)
            imported = LiteratureLibrary(root / "reimport.sqlite").ingest([archived])["records"][0]
            self.assertEqual(imported["content_sha256"], record["content_sha256"])
            self.assertEqual(imported.get("raw_sha256"), record.get("raw_sha256"))

    def test_body_fields_are_validated_and_cleared_for_abstract(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for field, invalid in (("raw_sha256", "not-a-sha256"),
                                   ("acquired_url", "file:///synthetic/source.xml"),
                                   ("raw_path", "invalid\x00path")):
                library = LiteratureLibrary(root / (field + ".sqlite"))
                with self.subTest(field=field), self.assertRaises(LibraryError):
                    library.ingest([verified_copy(root) | {field: invalid}])
            library = LiteratureLibrary(root / "abstract.sqlite")
            abstract = publication(raw_path=str(root / "rejected.xml"), raw_sha256="a" * 64,
                                   acquired_url="https://arxiv.org/html/2501.12345",
                                   acquisition={"status": "abstract_only", "attempts": []})
            record = library.ingest([abstract])["records"][0]
            for key in ("raw_path", "raw_sha256", "acquired_url"):
                self.assertIsNone(record.get(key), key)
                self.assertIsNone(record["provenance"][0].get(key), key)
            self.assertIsNone(record["provenance"][0].get("original_source_path"))

    def test_conflicting_acquisition_state_is_not_saved_as_fulltext(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            paper = verified_copy(root)
            paper["acquisition"] = {"status": "abstract_only", "attempts": []}
            with self.assertRaises(LibraryError):
                library.ingest([paper])


if __name__ == "__main__":
    unittest.main()
