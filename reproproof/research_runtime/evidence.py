"""Evidence locators resolve against verified bytes, independently of current documents."""

from contextlib import closing
import json
import re
import sqlite3

from .contracts import Fault, MIB, canonical, fields, integer, key, now, parse, require, safe_path, sha, uid
from .store import dump


def locate(data, selector):
    code = "EVIDENCE_LOCATION_MISMATCH"
    require(isinstance(selector, dict), code)
    if selector.get("type") == "text_span":
        fields(selector, "type char_start char_end", code)
        require(len(data) <= 5 * MIB, "SOURCE_TOO_LARGE")
        try:
            s = data.decode("utf-8")
        except UnicodeError:
            raise Fault(code) from None
        a, b = selector["char_start"], selector["char_end"]
        require(integer(a, 0, len(s)) and integer(b, a + 1, min(len(s), a + 4000)), code)
        return s[a:b], sha(s[a:b].encode())
    fields(selector, "type pointer", code)
    p = selector["pointer"]
    require(
        selector["type"] == "json_pointer"
        and isinstance(p, str)
        and (not p or p.startswith("/"))
        and not re.search(r"~(?![01])", p),
        code,
    )
    value = parse(data, code=code)
    for part in p.split("/")[1:]:
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            require(re.fullmatch(r"0|[1-9][0-9]{0,17}", part) and int(part) < len(value), code)
            value = value[int(part)]
        else:
            require(isinstance(value, dict) and part in value, code)
            value = value[part]
    raw = canonical(value)
    require(len(raw) <= 16384, code)
    return value, sha(raw)


def register(reg, db, reference, selector, origin=None):
    data = reg.read(db, reference)
    value, digest = locate(data, selector)
    identity = sha(canonical([reference, selector, origin]))
    old = db.execute("SELECT record FROM evidence WHERE identity=?", (identity,)).fetchone()
    if old:
        return dict(project_id=reg.project, created=False, evidence=json.loads(old[0]))
    record = dict(
        evidence_schema_version=1,
        evidence_id=uid(),
        project_id=reg.project,
        artifact_ref=reference,
        source_sha256=sha(data),
        selector=selector,
        selected_value=value,
        selected_sha256=digest,
        native_origin=origin,
        created_at=now(),
        locator_status="located",
        scientific_status="not_assessed",
    )
    db.execute(
        "INSERT INTO evidence VALUES(?,?,?,?)", (record["evidence_id"], reference, identity, dump(record))
    )
    return dict(project_id=reg.project, created=True, evidence=record)


def show(db, eid):
    row = db.execute("SELECT record FROM evidence WHERE id=?", (eid,)).fetchone()
    require(row, "NOT_FOUND")
    return json.loads(row[0])


def check(reg, db, eid):
    e = show(db, eid)
    try:
        result = reg.check(db, e["artifact_ref"])
    except Fault as exc:
        if exc.code != "REFERENCE_NOT_FOUND":
            raise
        result = dict(integrity_ok=False, checks=[dict(ref=e["artifact_ref"], status="reference_missing")])
    try:
        data = reg.read(db, e["artifact_ref"])
        v, h = locate(data, e["selector"])
        ok = (
            sha(data) == e["source_sha256"]
            and h == e["selected_sha256"]
            and canonical(v) == canonical(e["selected_value"])
        )
    except (Fault, OSError):
        ok = False
    return dict(
        project_id=reg.project,
        evidence_id=eid,
        checked_at=now(),
        integrity_ok=result["integrity_ok"],
        locator_ok=ok,
        checks=result["checks"],
        scientific_status="not_assessed",
    )


def import_rag(reg, path, store_key, document_id, version_id, chunk_id):
    key(store_key)
    path = safe_path(path)
    require(path.is_file() and not path.is_relative_to(reg.root), "INVALID_SOURCE")
    with reg.db():
        pass
    # SQLite may create empty WAL/SHM sidecars even with mode=ro. An
    # active WAL store must already provide its own readable sidecars.
    with path.open("rb") as header:
        wal = header.read(20)[18:20] == b"\x02\x02"
    if wal:
        require(all(safe_path(str(path) + s).is_file() for s in ("-wal", "-shm")), "RAG_READONLY_UNAVAILABLE")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            require(
                db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone() == ("1",),
                "UNSUPPORTED_RAG_SCHEMA",
            )
            for table, columns in {
                "documents": {"document_id", "current_version"},
                "versions": {"version_id", "document_id", "content_sha256", "access_level", "source_text"},
                "chunks": {"chunk_id", "content_sha256", "text", "char_start", "char_end"},
                "version_chunks": {"version_id", "chunk_id"},
            }.items():
                require(
                    columns <= {r[1] for r in db.execute(f"PRAGMA table_info({table})")},
                    "UNSUPPORTED_RAG_SCHEMA",
                )
            row = db.execute(
                """SELECT v.source_text,v.content_sha256,v.access_level,c.char_start,c.char_end,
                 c.text,c.content_sha256 FROM documents d JOIN versions v ON v.document_id=d.document_id
                 JOIN version_chunks vc ON v.version_id=vc.version_id JOIN chunks c ON c.chunk_id=vc.chunk_id
                 WHERE d.document_id=? AND v.version_id=? AND c.chunk_id=? AND length(CAST(v.source_text AS BLOB))<=?""",
                (document_id, version_id, chunk_id, 5 * MIB),
            ).fetchone()
    except sqlite3.Error:
        raise Fault("UNSUPPORTED_RAG_SCHEMA") from None
    require(row, "EVIDENCE_LOCATION_MISMATCH")
    text, digest, level, a, b, excerpt, chunk_digest = row
    require(
        isinstance(text, str) and level in ("abstract", "fulltext") and text.strip(),
        "EVIDENCE_LOCATION_MISMATCH",
    )
    raw = text.encode()
    selector = dict(type="text_span", char_start=a, char_end=b)
    require(
        sha(raw) == chunk_digest == digest and locate(raw, selector)[0] == excerpt,
        "EVIDENCE_LOCATION_MISMATCH",
    )
    origin = dict(
        type="rag_chunk",
        store_key=store_key,
        document_id=document_id,
        version_id=version_id,
        chunk_id=chunk_id,
        content_sha256=digest,
        access_level=level,
        char_start=a,
        char_end=b,
    )
    with reg.db(True) as db:
        r = reg.put(db, "rag:" + sha(canonical([store_key, document_id, version_id])), raw, "source.txt")[
            "record"
        ]
        return register(reg, db, r["ref"], selector, origin)
