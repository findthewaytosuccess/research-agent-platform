"""Persist only committed state. A running status is not a process health probe."""

import json
from .bindings import fingerprint, git_head, validate
from .contracts import MIB, POLICY, canonical, key, now, parse, require, sha, stable, uid
from .store import dump


def run(db, rid):
    row = db.execute("SELECT data FROM runs WHERE id=?", (rid,)).fetchone()
    require(row, "NOT_FOUND")
    return json.loads(row[0])


def tasks(db, rid):
    return [json.loads(v[0]) for v in db.execute("SELECT data FROM tasks WHERE run=? ORDER BY rowid", (rid,))]


def save_run(db, r):
    r["updated_at"] = now()
    db.execute("UPDATE runs SET data=? WHERE id=?", (dump(r), r["run_id"]))


def save_task(db, rid, t):
    db.execute("UPDATE tasks SET data=? WHERE run=? AND id=?", (dump(t), rid, t["task_id"]))


def event(db, rid, kind, task=None, attempt=None, **details):
    seq = db.execute("SELECT coalesce(max(seq),0)+1 FROM events WHERE run=?", (rid,)).fetchone()[0]
    data = dict(seq=seq, time=now(), event_type=kind, task_id=task, attempt_id=attempt, **details)
    db.execute("INSERT INTO events VALUES(?,?,?)", (rid, seq, dump(data)))


def create(reg, path, request_key):
    key(request_key)
    with reg.db():
        pass
    raw, _ = stable(path, MIB, reg.root)
    with reg.db() as db:
        old = db.execute("SELECT data FROM runs WHERE request_key=?", (request_key,)).fetchone()
        if old:
            require(reg.read(db, json.loads(old[0])["binding_ref"]) == raw, "REQUEST_CONFLICT")
        binding = parse(raw, MIB, "INVALID_BINDING")
        plan, by_id, refs = validate(reg, db, binding)
    manifest, digest = fingerprint()
    head = git_head()
    with reg.db(True) as db:
        previous = db.execute("SELECT data FROM runs WHERE request_key=?", (request_key,)).fetchone()
        if previous:
            r = json.loads(previous[0])
            require(reg.read(db, r["binding_ref"]) == raw, "REQUEST_CONFLICT")
        else:
            rid = uid()
            br = reg.put(db, "binding:" + rid, raw, "binding.json", plan=binding["plan_ref"], deps=refs)[
                "record"
            ]
            r = dict(
                run_id=rid,
                project_id=reg.project,
                request_key=request_key,
                binding_ref=br["ref"],
                binding_sha=br["sha256"],
                normalized_sha=sha(canonical(binding)),
                normalized_binding=binding,
                plan_ref=binding["plan_ref"],
                plan_sha=reg.record(db, binding["plan_ref"])["sha256"],
                bindings=by_id,
                limits=binding["limits"],
                input_refs=refs,
                toolchain_manifest=manifest,
                fingerprint=digest,
                git_head=head,
                policy_version=POLICY,
                status="queued",
                cancel_requested=False,
                generation=0,
                authorization=None,
                created_at=now(),
                updated_at=now(),
            )
            db.execute("INSERT INTO runs(id,request_key,data) VALUES(?,?,?)", (rid, request_key, dump(r)))
            for node in plan["tasks"]:
                tid = node["id"]
                t = dict(
                    task_id=tid,
                    handler=by_id[tid]["handler"],
                    depends_on=node["depends_on"],
                    status="pending",
                    attempt_count=0,
                    accepted_attempt_id=None,
                    outputs={},
                    error=None,
                    native_status=None,
                )
                db.execute("INSERT INTO tasks VALUES(?,?,?)", (rid, tid, dump(t)))
            event(db, rid, "created")
    return dict(
        created=not bool(previous),
        **{k: r[k] for k in ("project_id", "run_id", "status", "plan_ref", "binding_ref")}
    )


def status(reg, rid):
    with reg.db() as db:
        r = run(db, rid)
        items = tasks(db, rid)
        for t in items:
            t["attempts"] = [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT data FROM attempts WHERE run=? AND task=? ORDER BY no", (rid, t["task_id"])
                )
            ]
    return dict(
        project_id=reg.project,
        run_id=rid,
        status=r["status"],
        liveness="not_probed",
        plan_ref=r["plan_ref"],
        binding_ref=r["binding_ref"],
        tasks=items,
        outputs={t["task_id"]: t["outputs"] for t in items},
        error_summary=[t["error"] for t in items if t["error"]],
    )


def cancel(reg, rid):
    with reg.db(True) as db:
        r = run(db, rid)
        changed = not r["cancel_requested"] and r["status"] not in ("succeeded", "failed", "cancelled")
        if changed:
            r["cancel_requested"] = True
            if r["status"] in ("queued", "interrupted") and not any(
                t["status"] == "running" for t in tasks(db, rid)
            ):
                r["status"] = "cancelled"
                for t in tasks(db, rid):
                    if t["status"] == "pending":
                        t["status"] = "cancelled"
                        save_task(db, rid, t)
            save_run(db, r)
            event(db, rid, "cancel_requested")
        return dict(
            project_id=reg.project,
            run_id=rid,
            status=r["status"],
            cancel_requested=r["cancel_requested"],
            changed=changed,
        )


def resolve(db, r, t):
    refs = {}
    for port, source in r["bindings"][t["task_id"]]["inputs"].items():
        if "artifact_ref" in source:
            refs[port] = source["artifact_ref"]
        else:
            row = db.execute(
                "SELECT ref FROM outputs WHERE run=? AND task=? AND slot=?",
                (r["run_id"], source["task_id"], source["slot"]),
            ).fetchone()
            require(row, "INVALID_RUN_STATE")
            refs[port] = row[0]
    return refs


def precheck(reg, db, r):
    require(fingerprint()[1] == r["fingerprint"], "ENVIRONMENT_CHANGED")
    require(sha(reg.read(db, r["plan_ref"])) == r["plan_sha"], "INTEGRITY_ERROR", r["plan_ref"])
    raw = reg.read(db, r["binding_ref"])
    b = parse(raw, MIB)
    require(
        sha(raw) == r["binding_sha"]
        and sha(canonical(b)) == r["normalized_sha"]
        and canonical(b) == canonical(r["normalized_binding"])
        and r["bindings"] == {v["task_id"]: v for v in b["bindings"]}
        and r["limits"] == b["limits"],
        "INTEGRITY_ERROR",
        r["binding_ref"],
    )
    pending = list(r["input_refs"]) + [
        row[0] for row in db.execute("SELECT ref FROM outputs WHERE run=?", (r["run_id"],))
    ]
    seen = set()
    while pending:
        ref = pending.pop()
        if ref not in seen:
            seen.add(ref)
            reg.read(db, ref)
            pending.extend(reg.record(db, ref)["declared_dependencies"])
