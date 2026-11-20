"""A persistent project tree over the literature library's existing memberships."""

import sqlite3
import uuid
from contextlib import closing, contextmanager

SEPARATOR = " / "
TREE = """WITH RECURSIVE subtree(id,path) AS (
    SELECT id,path FROM library_folders WHERE id=?
    UNION ALL SELECT f.id,f.path FROM library_folders f JOIN subtree s ON f.parent_id=s.id
) """


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS library_folders(
            id TEXT PRIMARY KEY, parent_id TEXT REFERENCES library_folders(id),
            name TEXT NOT NULL, path TEXT NOT NULL UNIQUE);
        CREATE INDEX IF NOT EXISTS library_folders_parent ON library_folders(parent_id);
        CREATE INDEX IF NOT EXISTS collection_members ON collections(name,paper_id);
        CREATE TRIGGER IF NOT EXISTS catalog_legacy_collection AFTER INSERT ON collections
        WHEN NOT EXISTS(SELECT 1 FROM library_folders WHERE path=NEW.name)
        BEGIN
            INSERT INTO library_folders(id,name,path)
            VALUES(lower(hex(randomblob(16))),NEW.name,NEW.name);
        END;
    """)
    if not db.execute("SELECT 1 FROM settings WHERE key='folder_catalog'").fetchone():
        db.execute("""INSERT OR IGNORE INTO library_folders(id,name,path)
            SELECT lower(hex(randomblob(16))),name,name FROM (SELECT DISTINCT name FROM collections)""")
        db.execute("INSERT OR IGNORE INTO settings VALUES('folder_catalog','1')")


def folder(db, folder_id):
    row = db.execute("SELECT * FROM library_folders WHERE id=?", (folder_id,)).fetchone()
    if row is None:
        raise ValueError("项目或分类已不存在，请刷新文库。")
    return row


def label(name):
    if not isinstance(name, str):
        raise ValueError("请输入分类名称。")
    name = name.strip()
    if not name or len(name) > 100 or any(ord(c) < 32 for c in name) or SEPARATOR in name:
        raise ValueError("名称需为 1–100 个字符，不能含换行或层级分隔符「 / 」。")
    return name


class FolderCatalog:
    def __init__(self, connect):
        self.connect = connect

    @contextmanager
    def destination(self, fid):
        """Keep the destination alive until a chat has committed its assignment."""
        if fid is None:
            yield
            return
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            folder(db, fid)
            yield

    def get(self, fid):
        with closing(self.connect()) as db:
            return dict(folder(db, fid))

    def list(self):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rows = db.execute("""WITH RECURSIVE tree(root,id,path) AS (
                SELECT id,id,path FROM library_folders UNION ALL
                SELECT t.root,f.id,f.path FROM tree t JOIN library_folders f ON f.parent_id=t.id
            ) SELECT f.*,COUNT(DISTINCT c.paper_id) AS paper_count FROM library_folders f
              JOIN tree t ON t.root=f.id LEFT JOIN collections c ON c.name=t.path
              GROUP BY f.id ORDER BY f.path COLLATE NOCASE,f.id""")
            folders = [dict(r) for r in rows]
            counts = db.execute("""SELECT COUNT(*), COUNT(*) FILTER (WHERE NOT EXISTS(
                SELECT 1 FROM collections c WHERE c.paper_id=p.id)) FROM papers p""").fetchone()
        return {"folders": folders, "total": counts[0], "unfiled": counts[1]}

    def create(self, name, parent_id=None):
        name = label(name)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            path = folder(db, parent_id)["path"] + SEPARATOR + name if parent_id else name
            if len(path) > 120:
                raise ValueError("分类完整路径超过 120 个字符。")
            fid = uuid.uuid4().hex
            try:
                db.execute("INSERT INTO library_folders VALUES(?,?,?,?)", (fid, parent_id, name, path))
            except sqlite3.IntegrityError as exc:
                raise ValueError("该位置已有同名项目或分类。") from exc
            return dict(folder(db, fid))

    def rename(self, fid, name):
        name = label(name)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = folder(db, fid)
            old = current["path"]
            parent = current["parent_id"]
            new = folder(db, parent)["path"] + SEPARATOR + name if parent else name
            if new != old:
                rows = db.execute(TREE + "SELECT id,path FROM subtree", (fid,)).fetchall()
                try:
                    for row in rows:
                        path = new + row["path"][len(old) :]
                        if len(path) > 120:
                            raise ValueError("重命名后子分类的完整路径超过 120 个字符。")
                        db.execute("UPDATE library_folders SET path=? WHERE id=?", (path, row["id"]))
                        db.execute("UPDATE collections SET name=? WHERE name=?", (path, row["path"]))
                except sqlite3.IntegrityError as exc:
                    raise ValueError("已有同名项目或分类。") from exc
                db.execute("UPDATE library_folders SET name=? WHERE id=?", (name, fid))
            return dict(folder(db, fid))

    def delete_empty(self, fid, *, has_chats=None):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = folder(db, fid)
            if (
                db.execute("SELECT 1 FROM library_folders WHERE parent_id=?", (fid,)).fetchone()
                or db.execute("SELECT 1 FROM collections WHERE name=?", (row["path"],)).fetchone()
            ):
                raise ValueError("请先移出文献，并从最下层删除空子分类。")
            if has_chats and has_chats(fid):
                raise ValueError("请先移出项目中的对话；已删除的对话可在回收站恢复后移出。")
            db.execute("DELETE FROM library_folders WHERE id=?", (fid,))

    def membership(self, fid, paper_ids, operation, source_id=None):
        if operation not in {"add", "remove", "move"} or not 1 <= len(paper_ids) <= 100:
            raise ValueError("每次请选择 1–100 篇文献。")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            path = folder(db, fid)["path"]
            if operation == "move" and (not source_id or source_id == fid):
                raise ValueError("请选择不同的来源和目标分类。")
            source = folder(db, source_id)["path"] if operation == "move" else None
            changed = 0
            for pid in dict.fromkeys(paper_ids):
                if not db.execute("SELECT 1 FROM papers WHERE id=?", (pid,)).fetchone():
                    raise ValueError("所选文献已不存在。")
                if operation == "move":
                    removed = db.execute(
                        "DELETE FROM collections WHERE paper_id=? AND name=?", (pid, source)
                    ).rowcount
                    if (
                        not removed
                        and not db.execute(
                            "SELECT 1 FROM collections WHERE paper_id=? AND name=?", (pid, path)
                        ).fetchone()
                    ):
                        raise ValueError("所选文献的来源分类已改变，请刷新。")
                    db.execute("INSERT OR IGNORE INTO collections VALUES(?,?)", (pid, path))
                    changed += removed
                elif operation == "add":
                    changed += db.execute(
                        "INSERT OR IGNORE INTO collections VALUES(?,?)", (pid, path)
                    ).rowcount
                else:
                    changed += db.execute(
                        "DELETE FROM collections WHERE paper_id=? AND name=?", (pid, path)
                    ).rowcount
            return {"changed": changed, "folder_id": fid}
