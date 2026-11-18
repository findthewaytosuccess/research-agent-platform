"""Real SQLite idea persistence; no model, file-evidence or network access."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.ideas import IdeaStore, IdeaStoreError


class IdeaStoreTests(unittest.TestCase):
    def test_private_default_and_workflow_status_never_claim_verification(self):
        with TemporaryDirectory() as tmp:
            store = IdeaStore(Path(tmp) / "ideas.sqlite")
            idea = store.create({"title": "研究想法", "status": "tested"})
            self.assertFalse(idea["allow_remote"])
            self.assertEqual(idea["scientific_status"], "not_evaluated")
            self.assertEqual(idea["evidence_paths"], [])
            self.assertEqual(idea["authors"], [])
            changed = store.update(idea["id"], {"allow_remote": True, "status": "writing"})
            self.assertTrue(changed["allow_remote"])
            self.assertFalse(store.revisions(idea["id"])[0]["allow_remote"])
            self.assertEqual(changed["scientific_status"], "not_evaluated")

    def test_reopen_revisions_hashes_and_detached_records(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ideas.sqlite"
            store = IdeaStore(path)
            data = {"title": "Memory in optimization", "hypothesis": "The max accumulator changes drift.",
                    "tags": ["optimization"], "citation_ids": ["lib_" + "a" * 24]}
            first = store.create(data)
            data["tags"].append("mutated outside")
            first["tags"].append("mutated return")
            saved = store.get(first["id"])
            self.assertEqual(saved["tags"], ["optimization"])
            second = store.update(first["id"], {"limitations": "Finite horizon only", "authors": ["Researcher"]})
            reopened = IdeaStore(path)
            self.assertEqual(reopened.get(first["id"]), second)
            revisions = reopened.revisions(first["id"])
            self.assertEqual([r["version"] for r in revisions], [1, 2])
            self.assertEqual(revisions[0]["limitations"], "")
            self.assertEqual(revisions[1]["previous_sha256"], revisions[0]["content_sha256"])
            self.assertEqual(revisions[0]["created_at"], revisions[1]["created_at"])
            with closing(sqlite3.connect(path)) as connection, connection:
                for content, digest in connection.execute("SELECT content_json, content_sha256 FROM idea_revisions"):
                    self.assertEqual(hashlib.sha256(content.encode("utf-8")).hexdigest(), digest)
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("UPDATE idea_revisions SET content_sha256='fake'")
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("DELETE FROM idea_revisions")

    def test_noop_updates_do_not_make_revisions_and_queries_are_literal(self):
        with TemporaryDirectory() as tmp:
            store = IdeaStore(Path(tmp) / "ideas.sqlite")
            first = store.create({"title": "Alpha method", "tags": ["read", "read"], "motivation": "finite evidence"})
            second = store.create({"title": "Beta method", "tags": ["planned"]})
            unchanged = store.update(first["id"], {"title": " Alpha method ", "tags": ["read"]})
            self.assertEqual(unchanged["version"], 1)
            self.assertEqual(store.list(query="FINITE")[0]["id"], first["id"])
            self.assertEqual(store.list(tag="planned")[0]["id"], second["id"])
            self.assertEqual(store.list(query="%' OR 1=1 --"), [])
            self.assertEqual(store.list(query="%"), [])

    def test_paths_are_references_only_without_reading_or_execution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = IdeaStore(root / "ideas.sqlite")
            missing = root / "missing-evidence.json"
            script = root / "payload.py"
            marker = root / "should-not-exist"
            script.write_text(f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')", encoding="utf-8")
            with patch.object(Path, "read_text", side_effect=AssertionError("idea store must not read source files")):
                created = store.create({"title": "Path references", "evidence_paths": [str(missing), str(script)]})
                self.assertEqual(store.get(created["id"])["evidence_paths"], [str(missing), str(script)])
            self.assertFalse(marker.exists())
            self.assertFalse(missing.exists())

    def test_unknown_fields_types_sizes_and_credentials_fail_atomically(self):
        bad = [
            {"api_key": "sentinel"}, {"role": "system"}, {"scientific_status": "verified"},
            {"allow_remote": "true"}, {"status": "verified"}, {"language": "fr"},
            {"hypothesis": float("nan")}, {"motivation": {"text": "nested"}},
            {"title": ""}, {"title": "x" * 241}, {"limitations": "x" * 20001},
            {"tags": "tag"}, {"authors": [False]}, {"evidence_paths": ["x\x00y"]},
            {"citation_ids": ["not-a-library-id"]}, {"research_question": "bad\ud800"},
        ]
        with TemporaryDirectory() as tmp:
            store = IdeaStore(Path(tmp) / "ideas.sqlite")
            valid = store.create({"title": "Valid"})
            for fields in bad:
                with self.subTest(fields=repr(fields)), self.assertRaises(IdeaStoreError):
                    store.update(valid["id"], fields)
            self.assertEqual(store.get(valid["id"]), valid)
            self.assertEqual(len(store.revisions(valid["id"])), 1)
            for value in (None, [], "text", {"title": "Valid", "env": {"TOKEN": "sentinel"}}):
                with self.subTest(value=value), self.assertRaises(IdeaStoreError):
                    store.create(value)
            self.assertEqual(len(store.list()), 1)
            absent = "idea_" + "0" * 32
            self.assertIsNone(store.get(absent))
            self.assertEqual(store.revisions(absent), [])
            with self.assertRaises(IdeaStoreError):
                store.update(absent, {"title": "Unknown"})
            with self.assertRaises(IdeaStoreError):
                store.get("' OR 1=1")

    def test_concurrent_partial_updates_preserve_each_change_and_revision_chain(self):
        with TemporaryDirectory() as tmp:
            store = IdeaStore(Path(tmp) / "ideas.sqlite")
            idea = store.create({"title": "Concurrent idea"})
            fields = {"research_question": "Q", "motivation": "M", "hypothesis": "H",
                      "proposed_method": "P", "expected_contribution": "E", "limitations": "L"}
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = [pool.submit(store.update, idea["id"], {k: v}) for k, v in fields.items()]
                for future in futures:
                    future.result()
            latest = store.get(idea["id"])
            self.assertTrue(all(latest[k] == v for k, v in fields.items()))
            self.assertEqual(latest["version"], 7)
            self.assertEqual(len(store.revisions(idea["id"])), 7)

    def test_hash_corruption_is_detected_even_after_trigger_is_removed(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ideas.sqlite"
            store = IdeaStore(path)
            idea = store.create({"title": "Integrity"})
            with closing(sqlite3.connect(path)) as connection, connection:
                connection.execute("DROP TRIGGER idea_revision_no_update")
                connection.execute("UPDATE idea_revisions SET content_json=?", ('{"title":"tampered"}',))
            with self.assertRaisesRegex(IdeaStoreError, "hash mismatch"):
                store.get(idea["id"])


if __name__ == "__main__":
    unittest.main()
