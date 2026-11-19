"""Regression checks for selected-copy provenance; all inputs are synthetic."""
import copy
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.library import LibraryError, LiteratureLibrary
from reproproof import papers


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
    # sqlite3's context manager ends the transaction, but does not close the file.
    with closing(sqlite3.connect(library.path)) as db, db:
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
    def setUp(self):
        network = patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("Unexpected network"))
        network.start()
        self.addCleanup(network.stop)

    @staticmethod
    def database_snapshot(library):
        with closing(sqlite3.connect(library.path)) as db, db:
            return tuple(db.iterdump())

    def test_discovery_conflict_candidate_is_archived_without_promoting_evidence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            left = publication(id="original-left-source", provider="arxiv", arxiv_id="2501.12345v1")
            right = publication(id="original-right-source", arxiv_id="2501.54321v1")
            candidates = papers.deduplicate([left, right])
            self.assertEqual(len(candidates), 2)
            self.assertTrue(all(candidate["identity_conflict"] for candidate in candidates))
            selected = candidates[0]
            pid = library.ingest([selected])["paper_ids"][0]
            record = library.get(pid)
            self.assertIs(record["identity_conflict"], True)
            self.assertEqual(record["access_level"], "abstract")
            self.assertFalse(record["publication_metadata_verified"])
            self.assertNotEqual(record.get("acquisition", {}).get("status"), "fulltext_acquired")
            for field in ("raw_path", "raw_sha256", "acquired_url", "version", "license"):
                self.assertIsNone(record.get(field), field)
            self.assertIs(record["provenance"][0]["identity_conflict"], True)
            self.assertIn("original-left-source", {item.get("source_id") for item in record["provenance"]})
            archived = json.loads(Path(library.export(root / "export")["json"]).read_text())["records"][0]
            self.assertIs(archived["identity_conflict"], True)
            self.assertEqual(LiteratureLibrary(library.path).get(pid), record)
            before = self.database_snapshot(library)
            with self.assertRaisesRegex(LibraryError, "conflict"):
                library.ingest([candidates[1]])
            self.assertEqual(self.database_snapshot(library), before)
            library.ingest([publication(arxiv_id="2501.12345", identity_conflict=False)])
            self.assertIs(library.get(pid)["identity_conflict"], True)

    def test_identity_conflict_marker_requires_boolean_and_keeps_legacy_compatible(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            pid = library.ingest([publication()])["paper_ids"][0]
            before = self.database_snapshot(library)
            self.assertNotIn("identity_conflict", LiteratureLibrary(library.path).get(pid))
            for invalid in (None, "true", 1, {}, []):
                with self.subTest(invalid=invalid), self.assertRaises(LibraryError):
                    library.ingest([publication(identity_conflict=invalid)])
                self.assertEqual(self.database_snapshot(library), before)
            with self.assertRaises(LibraryError):
                library.ingest([publication(unknown_identity_field=True)])
            record = library.ingest([publication(identity_conflict=False)])["records"][0]
            self.assertIs(record["identity_conflict"], False)
            self.assertIs(record["provenance"][-1]["identity_conflict"], False)

    def test_conflict_source_history_cannot_import_unverified_body_claims(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            previous_source = {"id": "original-discovery-source", "provider": "arxiv", "doi": DOI,
                               "arxiv_id": "2501.12345v1", "url": "https://arxiv.org/abs/2501.12345v1",
                               "access_level": "fulltext", "raw_path": "rejected.pdf", "raw_sha256": "a" * 64,
                               "acquisition": {"status": "fulltext_acquired"}, "version": "publishedVersion",
                               "license": "unverified-license"}
            record = library.ingest([publication(identity_conflict=True, provenance=[previous_source])])["records"][0]
            source = next(item for item in record["provenance"] if item.get("source_id") == "original-discovery-source")
            self.assertEqual(source["access_level"], "metadata")
            self.assertIs(source["identity_conflict"], True)
            self.assertEqual(source["arxiv_id"], previous_source["arxiv_id"])
            for field in ("raw_path", "raw_sha256", "acquisition", "version", "license"):
                self.assertNotIn(field, source)
            self.assertEqual(record["access_level"], "abstract")
            invalid = publication(identity_conflict=True, provenance=[{"id": "x" * 601}])
            with self.assertRaises(LibraryError):
                library.ingest([invalid])

    def test_same_arxiv_conflicting_doi_rejects_without_changing_library(self):
        for level in ("abstract", "fulltext"):
            with self.subTest(level=level), TemporaryDirectory() as tmp:
                root = Path(tmp)
                library = LiteratureLibrary(root / "library.sqlite")
                original = verified_copy(root, version="acceptedVersion", license="CC BY", public=False)
                if level == "abstract":
                    original = publication(public=False)
                original["arxiv_id"] = "2501.12345v1"
                pid = library.ingest([original])["paper_ids"][0]
                library.update(pid, notes="Preserve the original evidence.", tags=["review"], reading_status="reading")
                before = self.database_snapshot(library)
                record_before = library.get(pid)
                incoming = verified_copy(root, name="foreign-doi", version="publishedVersion", license="other-license")
                incoming.update(doi="10.1234/another-publication", arxiv_id="2501.12345v2")
                with self.assertRaisesRegex(LibraryError, "conflict"):
                    library.ingest([incoming], collection="Must not be added")
                self.assertEqual(self.database_snapshot(library), before)
                self.assertEqual(library.get(pid), record_before)
                self.assertFalse(library.get(pid)["public"])
                exported = library.export(root / "export")
                self.assertNotIn("foreign-doi", Path(exported["json"]).read_text())

    def test_same_doi_conflicting_arxiv_rejects_without_changing_library(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            original = verified_copy(root, version="acceptedVersion", license="CC BY", public=False)
            original["arxiv_id"] = "2501.12345v1"
            pid = library.ingest([original])["paper_ids"][0]
            library.update(pid, notes="Keep this research note.", collection="Original collection")
            before = self.database_snapshot(library)
            incoming = verified_copy(root, name="foreign-arxiv")
            incoming.update(doi="https://doi.org/" + DOI.upper(), arxiv_id="2501.54321v1")
            with self.assertRaisesRegex(LibraryError, "conflict"):
                library.ingest([incoming])
            self.assertEqual(self.database_snapshot(library), before)
            self.assertEqual(Path(library.get(pid)["text_path"]).read_text(), original["text"])
            self.assertEqual(Path(original["raw_path"]).read_bytes(),
                             ("<article><body>Verified synthetic copy first</body></article>").encode())

    def test_conflicting_pmc_identity_is_rejected_without_schema_change(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            original = verified_copy(root) | {"pmcid": "pmc123"}
            pid = library.ingest([original])["paper_ids"][0]
            before = self.database_snapshot(library)
            incoming = verified_copy(root, name="foreign-pmc") | {"pmcid": "PMC456"}
            with self.assertRaisesRegex(LibraryError, "conflict"):
                library.ingest([incoming])
            self.assertEqual(self.database_snapshot(library), before)
            self.assertEqual(library.get(pid)["pmcid"], "PMC123")
            with closing(sqlite3.connect(library.path)) as db, db:
                columns = [row[1] for row in db.execute("PRAGMA table_info(papers)")]
                self.assertNotIn("pmcid", columns)
                self.assertEqual(db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0], "1")

    def test_missing_doi_can_be_filled_without_changing_selected_copy(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            original = verified_copy(root, version="acceptedVersion", license="CC BY", public=False)
            original.update(doi=None, arxiv_id="2501.12345v1")
            pid = library.ingest([original])["paper_ids"][0]
            before = library.get(pid)
            incoming = publication(arxiv_id="https://arxiv.org/abs/2501.12345v2",
                                   version="publishedVersion", license="unselected-license")
            self.assertEqual(library.ingest([incoming])["paper_ids"], [pid])
            after = library.get(pid)
            self.assertEqual(after["doi"], DOI)
            self.assertEqual(after["arxiv_id"], "2501.12345")
            for field in ("content_sha256", "local_text_path", "raw_path", "raw_sha256", "acquired_url",
                          "access_level", "public", "version", "license", "acquisition"):
                self.assertEqual(after.get(field), before.get(field), field)
            self.assertEqual(after["provenance"][:len(before["provenance"])], before["provenance"])

    def test_arxiv_doi_version_aliases_do_not_replace_selected_body(self):
        for base in ("2501.12345", "math.GT/0301234"):
            with self.subTest(base=base), TemporaryDirectory() as tmp:
                root = Path(tmp)
                library = LiteratureLibrary(root / "library.sqlite")
                original = verified_copy(root, version="acceptedVersion", license="CC BY", public=False)
                original.update(doi="10.48550/arxiv." + base + "v1", arxiv_id=base + "v1")
                pid = library.ingest([original])["paper_ids"][0]
                before = library.get(pid)
                incoming = publication(doi="10.48550/arxiv." + base + "v2", arxiv_id=base + "v2",
                                       version="publishedVersion", license="unselected-license")
                self.assertEqual(library.ingest([incoming])["paper_ids"], [pid])
                after = library.get(pid)
                self.assertEqual(len(library.list()), 1)
                self.assertEqual(after["doi"], before["doi"])
                for field in ("content_sha256", "local_text_path", "raw_path", "raw_sha256", "acquired_url",
                              "access_level", "public", "version", "license", "acquisition"):
                    self.assertEqual(after.get(field), before.get(field), field)
                self.assertEqual(Path(after["text_path"]).read_text(), original["text"])
                self.assertEqual(after["provenance"][:len(before["provenance"])], before["provenance"])

    def test_nonmatching_doi_version_suffixes_still_conflict(self):
        pairs = (("10.1234/experimentv1", "10.1234/experimentv2"),
                 ("10.48550/arxiv.not-an-idv1", "10.48550/arxiv.not-an-idv2"),
                 ("10.48550/arxiv.2501.12345v1", "10.48550/arxiv.2501.54321v2"))
        for first, second in pairs:
            with self.subTest(first=first, second=second), TemporaryDirectory() as tmp:
                root = Path(tmp)
                library = LiteratureLibrary(root / "library.sqlite")
                original = publication(doi=first, arxiv_id="2501.12345v1")
                library.ingest([original])
                before = self.database_snapshot(library)
                with self.assertRaisesRegex(LibraryError, "conflict"):
                    library.ingest([publication(doi=second, arxiv_id="2501.12345v2")])
                self.assertEqual(self.database_snapshot(library), before)

    def test_matching_identity_upgrades_a_complete_selected_copy(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            pid = library.ingest([publication(arxiv_id="2501.12345v1")])["paper_ids"][0]
            library.update(pid, notes="Keep this note through the upgrade.")
            selected = verified_copy(root, name="upgraded", version=None, license=None, public=False)
            selected["arxiv_id"] = "2501.12345v2"
            self.assertEqual(library.ingest([selected])["paper_ids"], [pid])
            after = library.get(pid)
            self.assertEqual(after["access_level"], "fulltext")
            self.assertEqual(after["acquisition"], selected["acquisition"])
            self.assertEqual(after["content_sha256"], hashlib.sha256(selected["text"].encode()).hexdigest())
            self.assertEqual(Path(after["text_path"]).read_text(), selected["text"])
            for field in ("raw_path", "raw_sha256", "acquired_url", "public", "version", "license"):
                self.assertEqual(after.get(field), selected[field], field)
            self.assertEqual(after["notes"], "Keep this note through the upgrade.")

    def test_batch_identity_conflict_rolls_back_all_rows_and_annotations(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            original = verified_copy(root, public=False) | {"arxiv_id": "2501.12345"}
            pid = library.ingest([original])["paper_ids"][0]
            library.update(pid, notes="Original note.", tags=["preserve"])
            before = self.database_snapshot(library)
            first = publication(title="A different synthetic publication", doi="10.1234/batch-first",
                                arxiv_id="2501.00001", text="This batch-only text must not become a library result.")
            conflict = verified_copy(root, name="batch-conflict")
            conflict.update(doi="10.1234/conflicting-batch-record", arxiv_id="2501.12345v2")
            last = publication(title="A final synthetic publication", doi="10.1234/batch-last", arxiv_id="2501.00002")
            with self.assertRaisesRegex(LibraryError, "conflict"):
                library.ingest([first, conflict, last], collection="Rejected batch")
            self.assertEqual(self.database_snapshot(library), before)
            self.assertEqual([record["id"] for record in library.list()], [pid])
            exported = library.export(root / "export")
            saved = Path(exported["json"]).read_text()
            for rejected in ("batch-first", "batch-last", "batch-conflict", "Rejected batch"):
                self.assertNotIn(rejected, saved)
            self.assertEqual(Path(library.get(pid)["text_path"]).read_text(), original["text"])

    def test_optional_pmc_identity_is_validated_and_survives_export(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = LiteratureLibrary(root / "library.sqlite")
            for invalid in ("not-a-pmc-id", 123, "PMC1" * 100):
                with self.subTest(invalid=invalid), self.assertRaises(LibraryError):
                    library.ingest([publication(pmcid=invalid)])
                self.assertEqual(library.list(), [])
            pid = library.ingest([publication(pmcid="pmc123")])["paper_ids"][0]
            record = LiteratureLibrary(library.path).get(pid)
            self.assertEqual(record["pmcid"], "PMC123")
            self.assertEqual(record["provenance"][0]["pmcid"], "PMC123")
            exported = library.export(root / "export")
            archived = json.loads(Path(exported["json"]).read_text())["records"][0]
            self.assertEqual(archived["pmcid"], "PMC123")
            restored = LiteratureLibrary(root / "restored.sqlite").ingest([archived])["records"][0]
            self.assertEqual(restored["pmcid"], "PMC123")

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
                with closing(sqlite3.connect(library.path)) as db, db:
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
                with closing(sqlite3.connect(library.path)) as db, db:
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
