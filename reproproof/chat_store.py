"""Local chat persistence with isolated SQLite connections for each operation.

Only user/assistant messages are stored. Chat history is returned as plain role
and content pairs; saved tool metadata never becomes system instructions.
"""
from contextlib import closing
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import uuid


SCHEMA_VERSION = 1
MAX_CONTENT_BYTES = 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024
METADATA_FIELDS = frozenset({"job_id", "result", "artifacts", "report_url", "status"})
STATUSES = frozenset({"pending", "running", "completed", "failed", "cancelled"})
_SECRET_FIELDS = frozenset({"api_key", "apikey", "authorization", "password", "access_token",
                            "refresh_token", "client_secret", "credentials", "secret", "secrets",
                            "headers", "env", "environment"})
_IDENTIFIER = re.compile(r"[0-9a-f]{32}\Z")


class ChatStoreError(ValueError):
    """A chat input or message ownership constraint was violated."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _identifier(value, name):
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ChatStoreError(name + " must be a generated 32-character lowercase hexadecimal identifier")
    return value


class ChatBusyError(ChatStoreError):
    """An active turn or research task still owns the conversation."""


def _title(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 120:
        raise ChatStoreError("chat title must contain 1–120 characters")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ChatStoreError("chat title must be valid UTF-8") from None
    return value.strip()


def _content(value, role):
    if not isinstance(value, str):
        raise ChatStoreError("message content must be text")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise ChatStoreError("message content must be valid UTF-8 text") from None
    if size > MAX_CONTENT_BYTES:
        raise ChatStoreError("message content exceeds the 1 MiB limit")
    if role == "user" and not value.strip():
        raise ChatStoreError("user message must not be empty")
    return value


def _json_safe(value, depth=0):
    """Reject credential-bearing metadata fields and non-JSON values.

This is structural protection for application metadata, not a promise that a
user cannot type a secret into ordinary chat content.
"""
    if depth > 24:
        raise ChatStoreError("message metadata is nested too deeply")
    if value is None or type(value) in (bool, int, str):
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise ChatStoreError("message metadata must contain finite numbers")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ChatStoreError("message metadata keys must be strings")
            normalized = key.casefold().replace("-", "_")
            if normalized in _SECRET_FIELDS or normalized.endswith("_api_key") or normalized.endswith("_apikey"):
                raise ChatStoreError("credentials must not be stored in message metadata")
            _json_safe(item, depth + 1)
        return
    if isinstance(value, list):
        for item in value:
            _json_safe(item, depth + 1)
        return
    raise ChatStoreError("message metadata must be JSON-compatible")


def _metadata(values):
    if set(values) - METADATA_FIELDS:
        raise ChatStoreError("unsupported message metadata field")
    if "job_id" in values:
        value = values["job_id"]
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
            raise ChatStoreError("job_id must be a bounded identifier")
    if "result" in values and not isinstance(values["result"], dict):
        raise ChatStoreError("result must be an object")
    if "artifacts" in values:
        items = values["artifacts"]
        if not isinstance(items, list) or len(items) > 1000:
            raise ChatStoreError("artifacts must contain at most 1000 links")
        for item in items:
            if (not isinstance(item, dict) or set(item) != {"name", "url"}
                    or any(not isinstance(item[k], str) or not item[k].strip() or len(item[k]) > 4096
                           for k in ("name", "url"))):
                raise ChatStoreError("each artifact requires bounded name and url text")
    if "report_url" in values and (not isinstance(values["report_url"], str) or len(values["report_url"]) > 4096):
        raise ChatStoreError("report_url must be text of at most 4096 characters")
    if "status" in values and (not isinstance(values["status"], str) or values["status"] not in STATUSES):
        raise ChatStoreError("unsupported message status")
    _json_safe(values)
    try:
        encoded = json.dumps(values, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_METADATA_BYTES:
            raise ChatStoreError("message metadata exceeds the 1 MiB limit")
    except (UnicodeError, TypeError, OverflowError, RecursionError):
        raise ChatStoreError("message metadata is not valid bounded JSON") from None
    # Round-trip detaches caller-owned objects from later modifications.
    return json.loads(encoded)


def _message(row):
    return {"id": row["id"], "role": row["role"], "content": row["content"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            **json.loads(row["metadata_json"])}


class ChatStore:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS chat_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chats(
                    id TEXT PRIMARY KEY, title TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS messages(
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL, chat_id TEXT NOT NULL REFERENCES chats(id),
                    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
                    content TEXT NOT NULL, metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS messages_chat_sequence ON messages(chat_id, sequence);
                CREATE INDEX IF NOT EXISTS chats_recency ON chats(updated_at DESC);
                CREATE TABLE IF NOT EXISTS chat_placement(
                    chat_id TEXT PRIMARY KEY REFERENCES chats(id), project_id TEXT, trashed_at TEXT);
                CREATE INDEX IF NOT EXISTS chat_project ON chat_placement(project_id,trashed_at);
                CREATE VIEW IF NOT EXISTS active_chats AS
                    SELECT c.*,p.project_id FROM chats c LEFT JOIN chat_placement p ON c.id=p.chat_id
                    WHERE p.trashed_at IS NULL;
            """)
            version = connection.execute("SELECT value FROM chat_settings WHERE key='schema_version'").fetchone()
            if version and version[0] != str(SCHEMA_VERSION):
                raise ChatStoreError("unsupported chat database schema version")
            connection.execute("INSERT OR IGNORE INTO chat_settings VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
            connection.commit()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")
        return connection

    def create(self, title="新研究", *, project_id=None):
        title = _title(title)
        identity, now = uuid.uuid4().hex, _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("INSERT INTO chats VALUES(?,?,?,?)", (identity, title, now, now))
            if project_id is not None:
                connection.execute("INSERT INTO chat_placement(chat_id,project_id) VALUES(?,?)",
                                   (identity, _identifier(project_id, "project_id")))
        return {"id": identity, "title": title, "created_at": now, "updated_at": now,
                "project_id": project_id, "messages": []}

    def rename(self, chat_id, title):
        """Rename one existing chat, preserving all messages and their ownership."""
        chat_id = _identifier(chat_id, "chat_id")
        title = _title(title)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute("UPDATE chats SET title=?,updated_at=? WHERE id=? AND NOT EXISTS (SELECT 1 FROM chat_placement p WHERE p.chat_id=chats.id AND p.trashed_at IS NOT NULL)", (title, _now(), chat_id))
            if changed.rowcount != 1:
                raise ChatStoreError("chat does not exist")
            row = connection.execute("SELECT * FROM active_chats WHERE id=?", (chat_id,)).fetchone()
            messages = connection.execute("SELECT * FROM messages WHERE chat_id=? ORDER BY sequence", (chat_id,)).fetchall()
            renamed = {**dict(row), "messages": [_message(message) for message in messages]}
        return renamed

    def list(self, *, project_id=None, trash=False):
        if project_id is not None:
            _identifier(project_id, "project_id")
        visibility = "IS NOT NULL" if trash else "IS NULL"
        scope = "AND p.project_id=?" if project_id is not None else ""
        with closing(self._connect()) as db:
            rows = db.execute(f"""
                SELECT c.*,p.project_id,p.trashed_at,COUNT(m.id) AS message_count
                FROM chats c LEFT JOIN chat_placement p ON c.id=p.chat_id
                LEFT JOIN messages m ON m.chat_id=c.id
                WHERE p.trashed_at {visibility} {scope}
                GROUP BY c.id ORDER BY COALESCE(p.trashed_at,c.updated_at) DESC,c.id DESC
            """, (project_id,) if project_id is not None else ()).fetchall()
        return [dict(row) for row in rows]

    def has_project_chats(self, project_id):
        with closing(self._connect()) as db:
            return db.execute("SELECT 1 FROM chat_placement WHERE project_id=? LIMIT 1", (project_id,)).fetchone() is not None

    def move(self, chat_id, project_id):
        _identifier(chat_id, "chat_id")
        if project_id is not None:
            _identifier(project_id, "project_id")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM active_chats WHERE id=?", (chat_id,)).fetchone():
                raise ChatStoreError("对话不存在或已进入回收站。")
            db.execute("""INSERT INTO chat_placement(chat_id,project_id) VALUES(?,?)
                ON CONFLICT(chat_id) DO UPDATE SET project_id=excluded.project_id""", (chat_id, project_id))
        return {"id":chat_id, "project_id":project_id}

    def set_trashed(self, chat_id, trashed):
        _identifier(chat_id, "chat_id")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT p.trashed_at FROM chats c LEFT JOIN chat_placement p ON c.id=p.chat_id
                                WHERE c.id=?""", (chat_id,)).fetchone()
            if row is None:
                raise ChatStoreError("对话不存在。")
            timestamp = row[0]
            if trashed and timestamp is None:
                active = db.execute("""SELECT 1 FROM messages WHERE chat_id=? AND role='assistant'
                    AND json_extract(metadata_json,'$.status') IN ('pending','running','queued') LIMIT 1""", (chat_id,)).fetchone()
                if not active and db.execute("SELECT 1 FROM sqlite_master WHERE name='cm_task'").fetchone():
                    active = db.execute("""SELECT 1 FROM cm_task WHERE chat=? AND status IN
                        ('queued','running','paused','pause_requested','cancel_requested') LIMIT 1""", (chat_id,)).fetchone()
                if active:
                    raise ChatBusyError("对话有进行中的任务，请等任务结束或先取消。")
                timestamp = _now()
                db.execute("""INSERT INTO chat_placement(chat_id,trashed_at) VALUES(?,?)
                    ON CONFLICT(chat_id) DO UPDATE SET trashed_at=excluded.trashed_at""", (chat_id, timestamp))
            elif not trashed:
                db.execute("UPDATE chat_placement SET trashed_at=NULL WHERE chat_id=?", (chat_id,))
                timestamp = None
        return {"id":chat_id,"trashed_at":timestamp}

    def exists(self,chat_id):
        chat_id=_identifier(chat_id,"chat_id")
        with closing(self._connect()) as db:return db.execute("SELECT 1 FROM active_chats WHERE id=?",(chat_id,)).fetchone() is not None

    def get(self, chat_id):
        chat_id = _identifier(chat_id, "chat_id")
        with closing(self._connect()) as connection:
            # Explicit read transaction gives the chat and message list one snapshot.
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM active_chats WHERE id=?", (chat_id,)).fetchone()
            if row is None:
                return None
            messages = connection.execute("SELECT * FROM messages WHERE chat_id=? ORDER BY sequence", (chat_id,)).fetchall()
            return {**dict(row), "messages": [_message(message) for message in messages]}

    def append(self, chat_id, role, content, **metadata):
        chat_id = _identifier(chat_id, "chat_id")
        if not isinstance(role, str) or role not in {"user", "assistant"}:
            raise ChatStoreError("message role must be user or assistant")
        content = _content(content, role)
        details = _metadata(metadata)
        if role == "user" and set(details) - {"status"}:
            raise ChatStoreError("tool results and job metadata belong to assistant messages")
        if role == "user":
            if details.get("status", "completed") != "completed":
                raise ChatStoreError("user messages are completed messages")
            details["status"] = "completed"
        else:
            details.setdefault("status", "completed" if content.strip() and ("result" in details or "job_id" not in details)
                               else "running" if content.strip() else "pending")
        details = _metadata(details)
        identity = uuid.uuid4().hex
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM active_chats WHERE id=?", (chat_id,)).fetchone() is None:
                raise ChatStoreError("chat does not exist")
            now = _now()
            connection.execute("""INSERT INTO messages(id,chat_id,role,content,metadata_json,created_at,updated_at)
                                  VALUES(?,?,?,?,?,?,?)""",
                               (identity, chat_id, role, content, json.dumps(details, ensure_ascii=False), now, now))
            connection.execute("UPDATE chats SET updated_at=? WHERE id=?", (now, chat_id))
            row = connection.execute("SELECT * FROM messages WHERE id=?", (identity,)).fetchone()
        return _message(row)

    def set_message(self, message_id, content, *, chat_id=None, **metadata):
        """Update an existing assistant message only; optionally require its chat ID.

        A completed result automatically marks the message completed. For a
        terminal error pass status='failed'; such messages are omitted from the
        research context. Role, chat ownership, ID and an existing job ID cannot
        be changed by this method.
        """
        message_id = _identifier(message_id, "message_id")
        if chat_id is not None:
            chat_id = _identifier(chat_id, "chat_id")
        content = _content(content, "assistant")
        changes = _metadata(metadata)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if row is None:
                raise ChatStoreError("message does not exist")
            if row["role"] != "assistant":
                raise ChatStoreError("only assistant messages may be updated")
            if chat_id is not None and row["chat_id"] != chat_id:
                raise ChatStoreError("message does not belong to this chat")
            previous = json.loads(row["metadata_json"])
            if "job_id" in changes and "job_id" in previous and changes["job_id"] != previous["job_id"]:
                raise ChatStoreError("an existing message job binding cannot be changed")
            details = {**previous, **changes}
            if "status" not in changes:
                if "result" in changes and content.strip():
                    details["status"] = "completed"
                elif not content.strip():
                    details["status"] = "pending"
                elif previous.get("status") in {"pending", "running"}:
                    details["status"] = "running"
            details = _metadata(details)
            now = _now()
            connection.execute("UPDATE messages SET content=?,metadata_json=?,updated_at=? WHERE id=?",
                               (content, json.dumps(details, ensure_ascii=False), now, message_id))
            connection.execute("UPDATE chats SET updated_at=? WHERE id=?", (now, row["chat_id"]))
            updated = connection.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
        return _message(updated)

    def history_to_context(self, chat_id, max_messages=6, max_chars=12000):
        """Newest bounded history, returned chronologically as user/assistant text.

        Pending/running/failed assistant text is never reused as a final answer.
        Input is context data: no saved metadata, tool response or content can
        create a system-role message through this API.
        """
        chat_id = _identifier(chat_id, "chat_id")
        if type(max_messages) is not int or not 1 <= max_messages <= 100:
            raise ChatStoreError("max_messages must be an integer in [1,100]")
        if type(max_chars) is not int or not 1 <= max_chars <= MAX_CONTENT_BYTES:
            raise ChatStoreError("max_chars must be an integer in [1,1048576]")
        chat = self.get(chat_id)
        if chat is None:
            raise ChatStoreError("chat does not exist")
        candidates = [message for message in chat["messages"] if message["content"].strip()
                      and (message["role"] == "user" or message.get("status") == "completed")]
        result, remaining = [], max_chars
        selected=candidates[-max_messages:]
        for index,message in enumerate(reversed(selected)):
            # Leave space for earlier turns. A long reply also retains its conclusion.
            share=max(1,remaining//(len(selected)-index))
            cap=min(remaining,max(share,remaining//2)) if index+1<len(selected) else remaining
            content=message["content"]
            if len(content)>cap and cap>=12:
                head=cap//2;text=content[:head]+" … "+content[-(cap-head-3):]
            else:text=content[:cap]
            result.append({"role": message["role"], "content": text})
            remaining -= len(text)
            if remaining == 0:
                break
        return list(reversed(result))
