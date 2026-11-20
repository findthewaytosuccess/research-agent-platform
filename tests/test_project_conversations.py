import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from reproproof.web import create_app


class ProjectConversations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        url = "http://localhost:8765"
        self.client = TestClient(create_app(out=self.root, auth_required=False), base_url=url, headers={"Origin": url})
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.store = self.client.app.state.workbench.chat_store

    def post(self, path, value):
        r = self.client.post("/api/" + path, json=value)
        self.assertLess(r.status_code, 300, r.text)
        return r.json()

    def project(self, title):
        return self.post("library/folders", {"name": title})["id"]

    def chats(self, **params):
        return [chat["id"] for chat in self.client.get("/api/chats", params=params).json()["chats"]]

    def test_multiple_chats_move_rename_and_restore(self):
        a, b = self.project("调度"), self.project("材料")
        one = self.post("chats", {"title": "实验", "project_id": a})["id"]
        two = self.post("chats", {"title": "阅读", "project_id": a})["id"]
        old = self.post("chats", {"title": "未分类"})["id"]
        self.store.append(one, "user", "保留原始观测")
        self.store.append(one, "assistant", "确认")
        snapshot = self.store.get(one)["messages"]
        self.assertEqual(set(self.chats(project_id=a)), {one, two})
        self.post(f"chats/{old}/move", {"project_id": b})
        self.post(f"chats/{one}/rename", {"title": "指标复核"})
        self.post(f"chats/{one}/move", {"project_id": b})
        self.assertEqual(self.chats(project_id=a), [two])
        self.assertEqual(set(self.chats(project_id=b)), {one, old})
        self.post("library/folders/" + b + "/rename", {"name": "材料科学"})
        self.assertEqual(self.store.get(one)["project_id"], b)
        removed = self.post(f"chats/{one}/trash", {})
        self.assertEqual(self.post(f"chats/{one}/trash", {}), removed)
        self.assertNotIn(one, self.chats())
        self.assertEqual(self.client.get("/api/chats/" + one).status_code, 404)
        self.assertEqual(self.chats(trash=True), [one])
        self.post(f"chats/{old}/move", {"project_id": None})
        self.assertGreaterEqual(
            self.client.post("/api/library/folders/" + b + "/delete", json={}).status_code, 400
        )
        self.post(f"chats/{one}/restore", {})
        self.assertEqual(self.chats(project_id=b), [one])
        restored = self.store.get(one)
        self.assertEqual((restored["title"], restored["messages"]), ("指标复核", snapshot))
        self.assertEqual(self.chats(trash=True), [])
        self.post(f"chats/{one}/move", {"project_id": None})
        self.post("library/folders/" + b + "/delete", {})

    def test_invalid_destination_and_inflight_chat(self):
        project = self.project("数值分析")
        one = self.post("chats", {"title": "运行中", "project_id": project})["id"]
        self.assertEqual(
            self.client.post(f"/api/chats/{one}/move", json={"project_id": "a" * 32}).status_code, 400
        )
        self.assertEqual(self.store.get(one)["project_id"], project)
        self.assertEqual(
            self.client.post("/api/chats", json={"title": "不应创建", "project_id": "a" * 32}).status_code,
            400,
        )
        self.assertEqual(self.chats(), [one])
        msg = self.store.append(one, "assistant", "", status="pending")
        self.assertEqual(self.client.post(f"/api/chats/{one}/trash", json={}).status_code, 409)
        self.store.set_message(msg["id"], "完成", chat_id=one, status="completed")
        self.post(f"chats/{one}/trash", {})
        with closing(sqlite3.connect(self.store.path)) as db:
            self.assertEqual(
                db.execute("SELECT content FROM messages WHERE id=?", (msg["id"],)).fetchone()[0], "完成"
            )
        self.assertFalse(self.store.exists(one))

    def test_existing_chats_are_unassigned_on_upgrade(self):
        from reproproof.chat_store import ChatStore

        dbfile = self.root / "previous.sqlite"
        store = ChatStore(dbfile)
        cid = store.create("迁移前")["id"]
        message = store.append(cid, "user", "原始消息")
        with closing(sqlite3.connect(dbfile)) as db, db:
            db.execute("DROP VIEW active_chats")
            db.execute("DROP TABLE chat_placement")
        reopened = ChatStore(dbfile)
        self.assertEqual(reopened.list()[0]["id"], cid)
        self.assertIsNone(reopened.get(cid)["project_id"])
        self.assertEqual(reopened.get(cid)["messages"][0]["id"], message["id"])
