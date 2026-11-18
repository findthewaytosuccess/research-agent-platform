"""Private-by-default research ideas with immutable, hash-checked revisions.

Idea workflow labels are user annotations, not scientific verification. Citation
IDs and evidence paths are stored as references only; this module does not read
evidence files, execute programs, contact models or make network requests.
"""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import uuid


SCHEMA_VERSION = 1
MAX_RECORD_BYTES = 256 * 1024
MAX_LIST_RESULTS = 500
STATUSES = frozenset({"idea", "planned", "tested", "writing"})
LANGUAGES = frozenset({"zh", "en"})
IDEA_ID = re.compile(r"idea_[0-9a-f]{32}\Z")
LIBRARY_ID = re.compile(r"lib_[0-9a-f]{24}\Z")
TEXT_LIMITS = {
    "title": 240,
    "research_question": 12000,
    "motivation": 20000,
    "hypothesis": 12000,
    "proposed_method": 20000,
    "expected_contribution": 12000,
    "limitations": 20000,
}
FIELDS = frozenset(TEXT_LIMITS) | {"tags", "status", "citation_ids", "evidence_paths",
                                      "authors", "language", "allow_remote"}


class IdeaStoreError(ValueError):
    """Invalid idea data or evidence of revision corruption."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _identifier(value):
    if not isinstance(value, str) or not IDEA_ID.fullmatch(value):
        raise IdeaStoreError("idea ID must be a generated idea_ identifier")
    return value


def _text(value, name, maximum, required=False):
    if not isinstance(value, str) or "\x00" in value or len(value) > maximum:
        raise IdeaStoreError(f"{name} must be text of at most {maximum} characters")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise IdeaStoreError(name + " must be valid UTF-8 text") from None
    result = value.strip()
    if required and not result:
        raise IdeaStoreError(name + " must not be empty")
    return result


def _string_list(value, name, count, maximum, pattern=None):
    if not isinstance(value, list) or len(value) > count:
        raise IdeaStoreError(f"{name} must be an array with at most {count} items")
    result = []
    for item in value:
        item = _text(item, name, maximum, required=True)
        if pattern and not pattern.fullmatch(item):
            raise IdeaStoreError(name + " contains an invalid identifier")
        if item not in result:
            result.append(item)
    return result


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))


def _digest(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _fields(value):
    if not isinstance(value, dict) or any(not isinstance(k, str) for k in value) or set(value) - FIELDS:
        raise IdeaStoreError("idea data contains unsupported fields; credentials and metadata are not accepted")


def _normalize(value):
    _fields(value)
    result = {name: _text(value.get(name, ""), name, maximum, name == "title")
              for name, maximum in TEXT_LIMITS.items()}
    result["tags"] = _string_list(value.get("tags", []), "tags", 30, 80)
    result["authors"] = _string_list(value.get("authors", []), "authors", 30, 300)
    result["citation_ids"] = _string_list(value.get("citation_ids", []), "citation_ids", 100, 80, LIBRARY_ID)
    # Do not resolve/open paths here. The writing/execution boundary must check
    # authorization and integrity before using any referenced evidence.
    result["evidence_paths"] = _string_list(value.get("evidence_paths", []), "evidence_paths", 50, 4096)
    for name, allowed, default in (("status", STATUSES, "idea"), ("language", LANGUAGES, "zh")):
        field = value.get(name, default)
        if not isinstance(field, str) or field not in allowed:
            raise IdeaStoreError("unsupported idea " + name)
        result[name] = field
    remote = value.get("allow_remote", False)
    if type(remote) is not bool:
        raise IdeaStoreError("allow_remote must be boolean")
    result["allow_remote"] = remote
    if len(_canonical(result).encode("utf-8")) > MAX_RECORD_BYTES:
        raise IdeaStoreError("idea content exceeds the 256 KiB record budget")
    return result


def _record(row):
    content = row["content_json"]
    if _digest(content) != row["content_sha256"]:
        raise IdeaStoreError("idea revision content hash mismatch")
    try:
        fields = _normalize(json.loads(content))
    except (ValueError, TypeError):
        raise IdeaStoreError("stored idea revision has invalid content") from None
    if _canonical(fields) != content:
        raise IdeaStoreError("stored idea revision is not canonical")
    return {**fields, "id": row["idea_id"], "version": row["version"],
            "content_sha256": row["content_sha256"], "previous_sha256": row["previous_sha256"],
            "created_at": row["idea_created_at"], "updated_at": row["revision_created_at"],
            "revision_created_at": row["revision_created_at"], "schema_version": SCHEMA_VERSION,
            "scientific_status": "not_evaluated"}


SELECT_RECORD = """
    SELECT r.idea_id, r.version, r.content_json, r.content_sha256,
           r.previous_sha256, r.created_at AS revision_created_at,
           i.created_at AS idea_created_at
    FROM idea_revisions r JOIN ideas i ON i.id = r.idea_id
"""


class IdeaStore:
    """SQLite store using a separate connection per operation for web workers.

    create requires only title; absent prose fields start empty. update is a
    partial field update; an unchanged normalized value does not add a revision.
    list returns the latest matching 500 records. get returns None for a missing
    valid ID, and revisions returns [] for a missing valid ID.
    """

    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS idea_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS ideas(
                    id TEXT PRIMARY KEY, current_revision INTEGER NOT NULL CHECK(current_revision > 0),
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS idea_revisions(
                    idea_id TEXT NOT NULL REFERENCES ideas(id), version INTEGER NOT NULL CHECK(version > 0),
                    content_json TEXT NOT NULL, content_sha256 TEXT NOT NULL,
                    previous_sha256 TEXT, created_at TEXT NOT NULL,
                    PRIMARY KEY(idea_id, version));
                CREATE INDEX IF NOT EXISTS ideas_recency ON ideas(updated_at DESC, id);
                CREATE TRIGGER IF NOT EXISTS idea_revision_no_update
                BEFORE UPDATE ON idea_revisions BEGIN
                    SELECT RAISE(ABORT, 'idea revisions are immutable');
                END;
                CREATE TRIGGER IF NOT EXISTS idea_revision_no_delete
                BEFORE DELETE ON idea_revisions BEGIN
                    SELECT RAISE(ABORT, 'idea revisions are immutable');
                END;
            """)
            row = connection.execute("SELECT value FROM idea_settings WHERE key='schema_version'").fetchone()
            if row and row[0] != str(SCHEMA_VERSION):
                raise IdeaStoreError("unsupported idea database schema version")
            connection.execute("INSERT OR IGNORE INTO idea_settings VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
            connection.commit()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=20000")
        return connection

    def create(self, value):
        normalized = _normalize(value)
        content = _canonical(normalized)
        identity, now = "idea_" + uuid.uuid4().hex, _now()
        with closing(self._connect()) as connection, connection:
            connection.execute("INSERT INTO ideas VALUES(?,1,?,?)", (identity, now, now))
            connection.execute("INSERT INTO idea_revisions VALUES(?,1,?,?,NULL,?)",
                               (identity, content, _digest(content), now))
            row = connection.execute(SELECT_RECORD + " WHERE r.idea_id=? AND r.version=1", (identity,)).fetchone()
            result = _record(row)
        return result

    def get(self, idea_id):
        idea_id = _identifier(idea_id)
        with closing(self._connect()) as connection:
            row = connection.execute(SELECT_RECORD + " WHERE r.idea_id=? AND r.version=i.current_revision", (idea_id,)).fetchone()
            return _record(row) if row else None

    def list(self, query="", tag=None):
        query = _text(query, "query", 600)
        if tag is not None:
            tag = _text(tag, "tag", 80, required=True)
        with closing(self._connect()) as connection:
            rows = connection.execute(SELECT_RECORD + " WHERE r.version=i.current_revision ORDER BY i.updated_at DESC,i.id").fetchall()
        # Literal casefold matching avoids SQL wildcard or injection semantics;
        # check before the result limit so a narrow query can find older ideas.
        wanted, result = query.casefold(), []
        for row in rows:
            value = _record(row)
            haystack = "\n".join(value[name] for name in TEXT_LIMITS).casefold()
            if wanted and wanted not in haystack and not any(wanted in t.casefold() for t in value["tags"]):
                continue
            if tag is not None and tag not in value["tags"]:
                continue
            result.append(value)
            if len(result) >= MAX_LIST_RESULTS:
                break
        return result

    def update(self, idea_id, changes):
        idea_id = _identifier(idea_id)
        _fields(changes)
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(SELECT_RECORD + " WHERE r.idea_id=? AND r.version=i.current_revision", (idea_id,)).fetchone()
            if row is None:
                raise IdeaStoreError("idea does not exist")
            current = _record(row)
            fields = {name: current[name] for name in FIELDS}
            normalized = _normalize({**fields, **changes})
            content = _canonical(normalized)
            digest = _digest(content)
            if digest == current["content_sha256"]:
                return current
            version, now = current["version"] + 1, _now()
            connection.execute("INSERT INTO idea_revisions VALUES(?,?,?,?,?,?)",
                               (idea_id, version, content, digest, current["content_sha256"], now))
            connection.execute("UPDATE ideas SET current_revision=?,updated_at=? WHERE id=?", (version, now, idea_id))
            row = connection.execute(SELECT_RECORD + " WHERE r.idea_id=? AND r.version=?", (idea_id, version)).fetchone()
            result = _record(row)
        return result

    def revisions(self, idea_id):
        idea_id = _identifier(idea_id)
        with closing(self._connect()) as connection:
            rows = connection.execute(SELECT_RECORD + " WHERE r.idea_id=? ORDER BY r.version", (idea_id,)).fetchall()
        result, previous = [], None
        for expected_version, row in enumerate(rows, 1):
            value = _record(row)
            if value["version"] != expected_version or value["previous_sha256"] != previous:
                raise IdeaStoreError("idea revision history is discontinuous")
            result.append(value)
            previous = value["content_sha256"]
        return result
