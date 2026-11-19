"""One project database; all accepted provenance shares the caller's transaction."""

from contextlib import contextmanager, closing
from datetime import datetime
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from .contracts import (
    Fault,
    MIB,
    UUID,
    canonical,
    fields,
    key,
    now,
    parse,
    ref,
    require,
    safe_path,
    sha,
    stable,
    uid,
    unprotected,
)
from ..task_dag import validate_draft, topological_sort, normalize_question

SCHEMA = """
CREATE TABLE project(id TEXT PRIMARY KEY);
CREATE TABLE artifacts(ref TEXT PRIMARY KEY, key TEXT COLLATE BINARY NOT NULL, version INTEGER NOT NULL,
                      record TEXT NOT NULL, UNIQUE(key,version));
CREATE TABLE artifact_edges(owner TEXT REFERENCES artifacts(ref), target TEXT REFERENCES artifacts(ref),
                           relation TEXT, PRIMARY KEY(owner,target,relation),CHECK(owner != target));
CREATE TABLE evidence(id TEXT PRIMARY KEY, artifact TEXT REFERENCES artifacts(ref), identity TEXT UNIQUE, record TEXT NOT NULL);
CREATE TABLE runs(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE,request_key TEXT UNIQUE,data TEXT NOT NULL);
CREATE TABLE tasks(run TEXT REFERENCES runs(id),id TEXT,data TEXT NOT NULL,PRIMARY KEY(run,id));
CREATE TABLE attempts(id TEXT PRIMARY KEY,run TEXT,task TEXT,no INTEGER,data TEXT NOT NULL,
  UNIQUE(run,task,no),FOREIGN KEY(run,task) REFERENCES tasks(run,id));
CREATE TABLE productions(run TEXT,task TEXT,attempt TEXT UNIQUE REFERENCES attempts(id),data TEXT NOT NULL,
  PRIMARY KEY(run,task),FOREIGN KEY(run,task) REFERENCES tasks(run,id));
CREATE TABLE outputs(run TEXT,task TEXT,slot TEXT,ref TEXT REFERENCES artifacts(ref),
  PRIMARY KEY(run,task,slot),FOREIGN KEY(run,task) REFERENCES productions(run,task));
CREATE TABLE events(run TEXT REFERENCES runs(id),seq INTEGER,data TEXT NOT NULL,PRIMARY KEY(run,seq));
CREATE TABLE claims(id TEXT PRIMARY KEY,run TEXT REFERENCES runs(id),attempt TEXT REFERENCES attempts(id),data TEXT);
CREATE TABLE links(claim TEXT REFERENCES claims(id),evidence TEXT REFERENCES evidence(id),relation TEXT,
                   PRIMARY KEY(claim,evidence,relation));
"""


def dump(obj):
    return canonical(obj).decode()


def validate_plan(data):
    try:
        p = parse(data, MIB, "INVALID_PLAN")
        fields(
            p,
            "schema_version plan_id question mode status execution_allowed generator tasks open_questions topological_order created_at",
            "INVALID_PLAN",
        )
        require(
            type(p["schema_version"]) is int
            and p["schema_version"] == 1
            and p["mode"] == "plan_only"
            and p["execution_allowed"] is False,
            "INVALID_PLAN",
        )
        require(
            re.fullmatch(UUID, p["plan_id"]) and normalize_question(p["question"]) == p["question"],
            "INVALID_PLAN",
        )
        stamp = datetime.fromisoformat(p["created_at"].replace("Z", "+00:00"))
        require(stamp.utcoffset() is not None and stamp.utcoffset().total_seconds() == 0, "INVALID_PLAN")
        g = p["generator"]
        fields(g, "provider model strategy", "INVALID_PLAN")
        require(
            (g == dict(provider="offline", model=None, strategy="fixed_offline_template"))
            or (
                g["provider"] in ("local", "deepseek")
                and g["strategy"] == "llm_json"
                and type(g["model"]) is str
                and g["model"].strip()
            ),
            "INVALID_PLAN",
        )
        tasks = []
        for node in p["tasks"]:
            require(node["approval_required"] is (node["kind"] == "experiment_execution"), "INVALID_PLAN")
            tasks.append({k: v for k, v in node.items() if k != "approval_required"})
        draft = dict(tasks=tasks, open_questions=p["open_questions"])
        require(
            validate_draft(draft) == draft and p["topological_order"] == topological_sort(tasks),
            "INVALID_PLAN",
        )
        status = (
            "needs_clarification" if all(t["kind"] == "clarify_requirements" for t in tasks) else "proposed"
        )
        require(status == p["status"], "INVALID_PLAN")
        return p
    except (TypeError, AttributeError, ValueError, KeyError, OverflowError):
        raise Fault("INVALID_PLAN") from None


class Registry:
    def __init__(self, root, project):
        self.root = safe_path(root)
        require(isinstance(project, str) and re.fullmatch(r"[\w-]{1,80}", project), "PROJECT_MISMATCH")
        self.project = project

    def init(self):
        if os.path.lexists(self.root):
            raise Fault("REGISTRY_EXISTS")
        unprotected(self.root)
        try:
            self.root.mkdir(parents=True)
        except FileExistsError:
            raise Fault("REGISTRY_EXISTS") from None
        for name in ("blobs", "tmp", "attempts"):
            (self.root / name).mkdir()
        with closing(sqlite3.connect(self.root / "registry.sqlite3")) as db, db:
            db.executescript(SCHEMA)
            db.execute("INSERT INTO project VALUES(?)", (self.project,))
        with closing(sqlite3.connect(self.root / "scheduler.lock.sqlite3")) as db:
            db.execute("CREATE TABLE lock_marker(id INTEGER)")
        return dict(project_id=self.project, registry_schema_version=1, registry_path=str(self.root))

    def local(self, name):
        p = safe_path(self.root / name)
        require(p.is_relative_to(self.root), "UNSAFE_PATH")
        return p

    def database(self, name):
        path = self.local(name)
        require(path.is_file(), "NOT_FOUND")
        for suffix in ("", "-journal", "-wal", "-shm"):
            p = self.local(name + suffix)
            require(not p.exists() or p.stat().st_nlink == 1, "UNSAFE_PATH")
        return path

    @contextmanager
    def db(self, write=False):
        path = self.database("registry.sqlite3")
        if write:
            unprotected(self.root)
        with closing(
            sqlite3.connect(
                path.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                uri=True,
                timeout=8,
                isolation_level=None,
            )
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                project = db.execute("SELECT id FROM project").fetchone()
                require(project and project[0] == self.project, "PROJECT_MISMATCH")
                yield db

    def record(self, db, reference):
        row = db.execute("SELECT record FROM artifacts WHERE ref=?", (ref(reference),)).fetchone()
        require(row is not None, "REFERENCE_NOT_FOUND", reference)
        import json

        return json.loads(row[0])

    def path(self, r):
        h = r["sha256"]
        require(
            isinstance(h, str)
            and re.fullmatch("[a-f0-9]{64}", h)
            and r["snapshot_relative_path"] == f"blobs/{h[:2]}/{h}",
            "UNSAFE_PATH",
        )
        return self.local(r["snapshot_relative_path"])

    def read(self, db, reference):
        r = self.record(db, reference)
        path = self.path(r)
        require(
            path.is_file() and path.stat().st_size == r["size_bytes"] <= 32 * MIB,
            "INTEGRITY_ERROR",
            reference,
        )
        data = path.read_bytes()
        require(sha(data) == r["sha256"], "INTEGRITY_ERROR", reference)
        return data

    def install(self, data):
        require(len(data) <= 32 * MIB, "SOURCE_TOO_LARGE")
        h = sha(data)
        p = self.local(f"blobs/{h[:2]}/{h}")
        if not p.exists():
            p.parent.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.local("tmp"), delete=False) as f:
                tmp = Path(f.name)
                try:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                except BaseException:
                    f.close()
                    tmp.unlink(missing_ok=True)
                    raise
            try:
                try:
                    os.link(tmp, p)
                except FileExistsError:
                    pass
            finally:
                tmp.unlink(missing_ok=True)
        require(p.stat().st_size == len(data) and sha(p.read_bytes()) == h, "INTEGRITY_ERROR")
        return h

    def stage_blob(self, db, data):
        unprotected(self.root)
        h = sha(data)
        path = self.local(f"blobs/{h[:2]}/{h}")
        if not path.exists():
            require(
                not db.execute(
                    "SELECT 1 FROM artifacts WHERE json_extract(record,'$.sha256')=? LIMIT 1", (h,)
                ).fetchone(),
                "INTEGRITY_ERROR",
            )
        self.install(data)
        return path.stat()

    def put(self, db, k, data, name, *, plan=None, deps=(), plan_id=None, staged=None):
        if plan is not None:
            require(self.record(db, plan)["kind"] == "plan", "INVALID_REFERENCE")
        require(
            isinstance(deps, (list, tuple)) and all(ref(d) for d in deps) and len(deps) == len(set(deps)),
            "INVALID_REFERENCE",
        )
        for d in deps:
            self.record(db, d)
        deps = sorted(deps, key=lambda d: (d.split("@")[0], int(d.split("@")[1])))
        h = sha(data)
        latest = db.execute(
            "SELECT ref FROM artifacts WHERE key=? ORDER BY version DESC LIMIT 1", (k,)
        ).fetchone()
        old = self.record(db, latest[0]) if latest else None
        if old:
            require(old["kind"] == ("plan" if plan_id else "file"), "INVALID_REFERENCE")
            if (h, len(data), plan, deps) == (
                old["sha256"],
                old["size_bytes"],
                old["plan_ref"],
                old["declared_dependencies"],
            ):
                self.read(db, old["ref"])
                return {"created": False, "record": old}
            require(not plan_id, "PLAN_ID_CONFLICT")
        # Never heal an already referenced missing or corrupt blob.
        if staged is None:
            self.stage_blob(db, data)
        else:
            current = self.local(f"blobs/{h[:2]}/{h}").stat()
            require(
                os.path.samestat(staged, current)
                and staged.st_mtime_ns == current.st_mtime_ns
                and current.st_size == len(data),
                "INTEGRITY_ERROR",
            )
        aid, version = (old["artifact_id"], old["version"] + 1) if old else (uid(), 1)
        r = dict(
            registry_schema_version=1,
            project_id=self.project,
            artifact_id=aid,
            key=k,
            kind="plan" if plan_id else "file",
            version=version,
            ref=f"{aid}@{version}",
            sha256=h,
            size_bytes=len(data),
            source_name=name,
            snapshot_relative_path=f"blobs/{h[:2]}/{h}",
            registered_at=now(),
            plan_ref=plan,
            declared_dependencies=deps,
            plan_id=plan_id,
            provenance_status="declared",
            scientific_status="not_assessed",
            access_scope="project_local",
        )
        db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", (r["ref"], k, version, dump(r)))
        db.executemany(
            "INSERT INTO artifact_edges VALUES(?,?,'declared_dependency')", [(r["ref"], d) for d in deps]
        )
        if plan:
            db.execute("INSERT INTO artifact_edges VALUES(?,?,'plan_association')", (r["ref"], plan))
        return {"created": True, "record": r}

    def register(self, path, k=None, plan=None, deps=()):
        if k is not None:
            key(k)
        with self.db():
            pass  # Check ownership before opening external material.
        data, _ = stable(path, MIB if k is None else 32 * MIB, self.root)
        pid = validate_plan(data)["plan_id"] if k is None else None
        unprotected(self.root)
        with self.db() as db:
            staged = self.stage_blob(db, data)
        with self.db(True) as db:
            return self.put(
                db,
                k or "plan:" + pid,
                data,
                Path(path).name,
                plan=plan,
                deps=deps,
                plan_id=pid,
                staged=staged,
            )

    def check(self, db, reference):
        r = self.record(db, reference)
        checks = []
        for d in dict.fromkeys(
            [reference, *([r["plan_ref"]] if r["plan_ref"] else []), *r["declared_dependencies"]]
        ):
            try:
                item = self.record(db, d)
                p = self.path(item)
                if not p.exists():
                    state = "content_missing"
                else:
                    self.read(db, d)
                    state = "content_ok"
            except Fault as e:
                state = {"UNSAFE_PATH": "unsafe_path", "REFERENCE_NOT_FOUND": "reference_missing"}.get(
                    e.code, "content_mismatch"
                )
            except OSError:
                state = "content_unreadable"
            checks.append(dict(ref=d, status=state))
        return dict(
            project_id=self.project,
            ref=reference,
            scope="self_and_direct_references",
            checked_at=now(),
            integrity_ok=all(c["status"] == "content_ok" for c in checks),
            checks=checks,
            scientific_status="not_assessed",
        )
