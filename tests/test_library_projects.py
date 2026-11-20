"""Project folders share one paper identity and retain the existing library API."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from reproproof.library import LiteratureLibrary, organize_documents
from reproproof.web import create_app


def paper(title, doi):
    return dict(
        title=title,
        doi=doi,
        provider="crossref",
        abstract="Public benchmark abstract.",
        access_level="abstract",
        public=True,
    )


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.dbpath = self.work / "library.sqlite"
        self.lib = LiteratureLibrary(self.dbpath)
        self.doc = paper("A reproducible comparison of forecasting errors", "10.1234/sample1")

    def test_populated_legacy_library_is_migrated_idempotently(self):
        pid = self.lib.ingest([self.doc], "历史资料 / 原名称")["paper_ids"][0]
        self.lib.update(pid, notes="已有笔记", reading_status="reading", tags=["复核"])
        original = self.lib.get(pid)
        with closing(sqlite3.connect(self.dbpath)) as db, db:
            db.execute("DROP TRIGGER catalog_legacy_collection")
            db.execute("DROP TABLE library_folders")
            db.execute("DELETE FROM settings WHERE key='folder_catalog'")
        first = LiteratureLibrary(self.dbpath)
        folder = first.folders.list()["folders"][0]
        self.assertIsNone(folder["parent_id"])
        self.assertEqual(folder["name"], "历史资料 / 原名称")
        self.assertEqual(first.list(folder_id=folder["id"]), [original])
        second = LiteratureLibrary(self.dbpath)
        self.assertEqual(first.folders.list(), second.folders.list())
        self.assertEqual(second.get(pid), original)

    def test_sibling_names_multiple_memberships_and_safe_removal(self):
        folders = self.lib.folders
        left = folders.create("材料")
        right = folders.create("调度")
        child = folders.create("综述", left["id"])
        other = folders.create("综述", right["id"])
        pid = self.lib.ingest([self.doc], folder_id=child["id"])["paper_ids"][0]
        self.assertEqual(folders.membership(left["id"], [pid, pid], "add")["changed"], 1)
        self.assertEqual(folders.membership(left["id"], [pid], "add")["changed"], 0)
        folders.membership(other["id"], [pid], "add")
        counts = {f["id"]: f["paper_count"] for f in folders.list()["folders"]}
        self.assertEqual(counts[left["id"]], 1)
        with self.assertRaises(ValueError):
            folders.rename(left["id"], right["name"])
        with self.assertRaises(ValueError):
            folders.delete_empty(right["id"])
        with self.assertRaises(ValueError):
            folders.membership(right["id"], [pid, "missing"], "add")
        self.assertNotIn(right["path"], self.lib.get(pid)["collections"])
        folders.rename(left["id"], "材料科学")
        self.assertEqual(self.lib.list(collection="材料"), [])
        self.assertEqual(self.lib.list(collection="材料科学 / 综述")[0]["id"], pid)
        self.assertEqual(self.lib.list(folder_id=child["id"])[0]["id"], pid)
        self.assertEqual(self.lib.list(folder_id=left["id"], query="forecast")[0]["id"], pid)
        self.assertEqual(len(self.lib.list()), 1)
        for scope in (child, left, other):
            folders.membership(scope["id"], [pid], "remove")
        self.assertEqual(self.lib.list(unfiled=True)[0]["id"], pid)
        self.assertEqual(folders.list()["unfiled"], 1)
        folders.delete_empty(child["id"])
        self.assertEqual(self.lib.get(pid)["collections"], [])

    def test_move_is_atomic_and_keeps_unrelated_memberships(self):
        folders = self.lib.folders
        src, dst, extra = (folders.create(name)["id"] for name in ("原项目", "目标项目", "共同资料"))
        pid = self.lib.ingest([self.doc], folder_id=src)["paper_ids"][0]
        other = self.lib.ingest([paper("Other work", "10.1234/other")], folder_id=extra)["paper_ids"][0]
        folders.membership(extra, [pid], "add")
        with self.assertRaises(ValueError):
            folders.membership(dst, [pid, other], "move", src)
        self.assertEqual(set(self.lib.get(pid)["collections"]), {"原项目", "共同资料"})
        self.assertEqual(folders.membership(dst, [pid], "move", src)["changed"], 1)
        self.assertEqual(folders.membership(dst, [pid], "move", src)["changed"], 0)
        self.assertEqual(set(self.lib.get(pid)["collections"]), {"目标项目", "共同资料"})

    def test_ingest_uses_queued_id_after_rename(self):
        project = self.lib.folders.create("旧名")
        self.lib.folders.rename(project["id"], "新名")
        result = organize_documents(
            [self.doc], self.dbpath, self.work / "output", "旧名", folder_id=project["id"]
        )
        self.assertEqual(result["collection"], "新名")
        self.assertEqual(result["ingest"]["records"][0]["collections"], ["新名"])
        self.assertEqual(result["exports"]["count"], 1)

    def test_api_filters_exports_and_empty_folders(self):
        app = create_app(out=self.work, auth_required=False)
        base = "http://127.0.0.1:8765"
        with TestClient(app, base_url=base, headers={"Origin": base}) as client:

            def post(url, payload):
                response = client.post("/api/library" + url, json=payload)
                self.assertLess(response.status_code, 300, response.text)
                return response.json()

            parent = post("/folders", {"name": "遥感"})
            child = post("/folders", {"name": "时序", "parent_id": parent["id"]})
            self.assertEqual(client.get("/api/library/folders").json()["folders"][0]["paper_count"], 0)
            pid = self.lib.ingest([self.doc], folder_id=child["id"])["paper_ids"][0]
            self.lib.ingest([paper("Independent material controls", "10.1234/sample2")], "材料")
            found = client.get("/api/library", params={"folder_id": parent["id"], "q": "forecast"}).json()
            self.assertEqual([p["id"] for p in found["papers"]], [pid])
            exported = post("/export", {"folder_id": parent["id"]})
            self.assertEqual(exported["count"], 1)
            url = next(v["url"] for v in exported["exports"] if v["name"].endswith(".json"))
            self.assertEqual(client.get(url).json()["records"][0]["id"], pid)
            post("/folders/" + child["id"] + "/members", {"paper_ids": [pid], "operation": "remove"})
            self.assertEqual(post("/export", {"unfiled": True})["count"], 1)
            post("/folders/" + child["id"] + "/delete", {})
            self.assertEqual(client.get("/api/library", params={"folder_id": child["id"]}).status_code, 400)
