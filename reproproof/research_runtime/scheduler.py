"""Single-host scheduler: one lock database, short business transactions, fenced acceptance."""

from contextlib import closing, contextmanager
import json
import sqlite3
import time
from . import acceptance, ledger
from .contracts import Fault, MIB, canonical, fields, io_error_code, now, parse, require, stable, uid
from .process import Worker
from .store import dump

RETRY = {"ATTEMPT_TIMEOUT", "WORKER_EXIT", "TEMPORARY_IO", "INTERRUPTED"}


@contextmanager
def exclusive(reg):
    path = reg.database("scheduler.lock.sqlite3")
    from .contracts import unprotected

    unprotected(reg.root)
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0.15, isolation_level=None)
    ) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                raise Fault("WORKFLOW_BUSY") from None
            raise Fault("STORAGE_ERROR") from None
        # An explicitly started writer may need to roll back SQLite's hot
        # journal after a killed scheduler. A mode=ro status query must not.
        with reg.db(True):
            pass
        yield


def _attempt(db, aid):
    return json.loads(db.execute("SELECT data FROM attempts WHERE id=?", (aid,)).fetchone()[0])


def _finish_attempt(db, a, status, code, exit_code, elapsed):
    a.update(status=status, error=code, exit_code=exit_code, ended_at=now(), elapsed_seconds=elapsed)
    db.execute("UPDATE attempts SET data=? WHERE id=?", (dump(a), a["attempt_id"]))


def _failed(db, r, t, a, code, exit_code=None, elapsed=None):
    status = {"ATTEMPT_TIMEOUT": "timed_out", "INTERRUPTED": "interrupted", "CANCELLED": "cancelled"}.get(
        code, "failed"
    )
    _finish_attempt(db, a, status, code, exit_code, elapsed)
    if code == "CANCELLED":
        t.update(status="cancelled", error=code)
    elif code in RETRY and t["attempt_count"] < r["limits"]["max_attempts"]:
        t.update(status="pending", error=code)
    else:
        t.update(status="failed", error="RETRY_EXHAUSTED" if code in RETRY else code)
    ledger.save_task(db, r["run_id"], t)
    ledger.event(db, r["run_id"], "attempt_" + status, t["task_id"], a["attempt_id"], error=code)


def _recover(db, r, code):
    for t in ledger.tasks(db, r["run_id"]):
        if t["status"] == "running":
            row = db.execute(
                "SELECT data FROM attempts WHERE run=? AND task=? AND no=?",
                (r["run_id"], t["task_id"], t["attempt_count"]),
            ).fetchone()
            _failed(db, r, t, json.loads(row[0]), code)
        elif t["status"] == "pending" and code == "CANCELLED":
            t.update(status="cancelled", error=code)
            ledger.save_task(db, r["run_id"], t)


def begin(reg, rid, resume):
    with reg.db() as db:
        r = ledger.run(db, rid)
        if not r["cancel_requested"] and r["status"] not in ("failed", "cancelled"):
            ledger.precheck(reg, db, r)
    with reg.db(True) as db:
        r = ledger.run(db, rid)
        s = r["status"]
        if s == "succeeded" or (resume and s in ("failed", "cancelled")):
            return False
        require(
            (resume and s in ("interrupted", "running")) or (not resume and s == "queued"),
            "INVALID_RUN_STATE",
        )
        if r["cancel_requested"]:
            _recover(db, r, "CANCELLED")
            r["status"] = "cancelled"
            ledger.save_run(db, r)
            ledger.event(db, rid, "cancelled")
            return False
        if resume:
            require(r["authorization"] is not None, "INVALID_RUN_STATE")
            _recover(db, r, "INTERRUPTED")
        else:
            r["authorization"] = {
                k: r[k]
                for k in ("run_id", "plan_ref", "plan_sha", "binding_ref", "binding_sha", "policy_version")
            }
            r["authorization"].update(
                entry="cli_explicit",
                accepted_at=now(),
                handlers=sorted({b["handler"] for b in r["bindings"].values()}),
            )
        r.update(status="running", generation=r["generation"] + 1)
        ledger.save_run(db, r)
        ledger.event(db, rid, "resumed" if resume else "started", generation=r["generation"])
        return True


def _next(reg, rid):
    with reg.db(True) as db:
        r = ledger.run(db, rid)
        items = ledger.tasks(db, rid)
        if r["cancel_requested"]:
            return "cancel", None
        states = {t["task_id"]: t["status"] for t in items}
        for t in items:
            if t["status"] == "pending" and any(
                states[d] in ("failed", "blocked", "cancelled") for d in t["depends_on"]
            ):
                t.update(status="blocked", error="DEPENDENCY_FAILED")
                ledger.save_task(db, rid, t)
                ledger.event(db, rid, "blocked", t["task_id"])
                return "again", None
        for t in items:
            if t["status"] != "pending" or not all(states[d] == "succeeded" for d in t["depends_on"]):
                continue
            aid = uid()
            tid = t["task_id"]
            refs = ledger.resolve(db, r, t)
            t.update(status="running", attempt_count=t["attempt_count"] + 1, error=None)
            a = dict(
                attempt_id=aid,
                run_id=rid,
                task_id=tid,
                attempt_no=t["attempt_count"],
                generation=r["generation"],
                started_at=now(),
                ended_at=None,
                status="running",
                inputs=refs,
                workdir="attempts/" + aid,
                error=None,
                exit_code=None,
                elapsed_seconds=None,
            )
            db.execute("INSERT INTO attempts VALUES(?,?,?,?,?)", (aid, rid, tid, a["attempt_no"], dump(a)))
            ledger.save_task(db, rid, t)
            ledger.event(db, rid, "attempt_started", tid, aid)
            return "launch", (r, t, a)
        if "running" in states.values():
            return "wait", None
        r["status"] = "succeeded" if all(s == "succeeded" for s in states.values()) else "failed"
        ledger.save_run(db, r)
        ledger.event(db, rid, r["status"])
        return "end", None


def _fence(db, rid, aid):
    r = ledger.run(db, rid)
    a = _attempt(db, aid)
    require(not r["cancel_requested"], "CANCELLED")
    require(
        r["status"] == "running" and a["generation"] == r["generation"] and a["status"] == "running",
        "STALE_ATTEMPT",
    )
    require(a["workdir"] == "attempts/" + aid and a["run_id"] == rid, "STALE_ATTEMPT")
    t = next(t for t in ledger.tasks(db, rid) if t["task_id"] == a["task_id"])
    require(
        t["status"] == "running" and t["attempt_count"] == a["attempt_no"] and not t["accepted_attempt_id"],
        "STALE_ATTEMPT",
    )
    return r, t, a


def commit_result(reg, rid, aid, proposal, elapsed, hook, deadline=None):
    with reg.db() as db:
        r, t, a = _fence(db, rid, aid)
        work = reg.local(a["workdir"])
        ready = acceptance.validate_result(reg, db, r, t, a["inputs"], work, proposal)
        # Keep bulk file verification, hashing and fsync outside the acceptance write lock.
        from .contracts import unprotected

        unprotected(reg.root)
        ready["staged"] = {name: reg.stage_blob(db, data) for name, data in ready.get("files", {}).items()}
    require(deadline is None or time.monotonic() < deadline, "ATTEMPT_TIMEOUT")
    with reg.db(True) as db:
        r, t, a = _fence(db, rid, aid)
        refs = ledger.resolve(db, r, t)
        require(refs == a["inputs"], "INVALID_BINDING")
        for reference in refs.values():
            reg.read(db, reference)
        outputs = acceptance.accept(reg, db, r, t, aid, refs, ready)
        require(deadline is None or time.monotonic() < deadline, "ATTEMPT_TIMEOUT")
        tid = t["task_id"]
        production = dict(
            provenance_mode="runtime_observed",
            attempt_id=aid,
            handler=t["handler"],
            fingerprint=r["fingerprint"],
            inputs=refs,
            outputs=outputs,
            native_id=ready.get("native_id"),
            native_status=ready.get("status"),
            native_evidence=ready.get("native_evidence"),
        )
        db.execute("INSERT INTO productions VALUES(?,?,?,?)", (rid, tid, aid, dump(production)))
        db.executemany("INSERT INTO outputs VALUES(?,?,?,?)", [(rid, tid, s, d) for s, d in outputs.items()])
        _finish_attempt(db, a, "succeeded", None, 0, elapsed)
        t.update(
            status="succeeded",
            accepted_attempt_id=aid,
            outputs=outputs,
            native_status=production["native_status"],
            error=None,
        )
        ledger.save_task(db, rid, t)
        ledger.event(db, rid, "accepted", tid, aid, outputs=outputs)
        if hook:
            hook("before_commit", tid, aid)
    if hook:
        hook("after_commit", tid, aid)


def _error(reg, rid, aid, code, exit_code=None, elapsed=None):
    with reg.db(True) as db:
        r = ledger.run(db, rid)
        a = _attempt(db, aid)
        if a["status"] != "running":
            return
        t = next(t for t in ledger.tasks(db, rid) if t["task_id"] == a["task_id"])
        _failed(db, r, t, a, "CANCELLED" if r["cancel_requested"] else code, exit_code, elapsed)


def schedule(reg, rid, *, resume=False, worker_factory=Worker, hook=None):
    live = {}

    def stop_all(error=None):
        for aid, worker in list(live.items()):
            exit_code = worker.close(True)
            del live[aid]
            if error:
                _error(reg, rid, aid, error, exit_code, time.monotonic() - worker.started)

    with exclusive(reg):
        if not begin(reg, rid, resume):
            return ledger.status(reg, rid)
        with reg.db() as db:
            limits = ledger.run(db, rid)["limits"]
        try:
            while True:
                with reg.db() as db:
                    cancelled = ledger.run(db, rid)["cancel_requested"]
                if cancelled:
                    stop_all("CANCELLED")
                    with reg.db(True) as db:
                        r = ledger.run(db, rid)
                        _recover(db, r, "CANCELLED")
                        r["status"] = "cancelled"
                        ledger.save_run(db, r)
                        ledger.event(db, rid, "cancelled")
                    break
                while len(live) < limits["max_concurrency"]:
                    action, arg = _next(reg, rid)
                    if action == "again":
                        continue
                    if action == "end":
                        return ledger.status(reg, rid)
                    if action != "launch":
                        break
                    r, t, a = arg
                    aid = a["attempt_id"]
                    work = reg.local(a["workdir"])
                    started = time.monotonic()
                    try:
                        work.mkdir()
                        with reg.db() as db:
                            req = acceptance.prepare(reg, db, r, t, a["inputs"], work)
                        (work / "request.json").write_bytes(canonical(req))
                        require(time.monotonic() - started < limits["timeout_seconds"], "ATTEMPT_TIMEOUT")
                        live[aid] = worker_factory(work)
                        live[aid].started = started
                        if hook:
                            hook("launched", t["task_id"], aid)
                    except (OSError, Fault) as e:
                        _error(reg, rid, aid, e.code if isinstance(e, Fault) else io_error_code(e))
                for aid, worker in list(live.items()):
                    elapsed = time.monotonic() - worker.started
                    timeout = elapsed >= limits["timeout_seconds"]
                    if worker.proc.poll() is None and not timeout:
                        continue
                    exit_code = worker.close(timeout)
                    del live[aid]
                    try:
                        require(not timeout, "ATTEMPT_TIMEOUT")
                        require(exit_code == 0, "WORKER_EXIT")
                        result = parse(
                            stable(worker.work / "result.json", MIB)[0], MIB, "NATIVE_VALIDATION_FAILED"
                        )
                        if result.get("ok") is not True:
                            fields(result, "ok error", "NATIVE_VALIDATION_FAILED")
                            require(
                                result["ok"] is False
                                and result["error"]
                                in ("TEMPORARY_IO", "STORAGE_ERROR", "NATIVE_VALIDATION_FAILED"),
                                "NATIVE_VALIDATION_FAILED",
                            )
                            raise Fault(result["error"])
                        fields(result, "ok proposal", "NATIVE_VALIDATION_FAILED")
                        commit_result(
                            reg,
                            rid,
                            aid,
                            result["proposal"],
                            elapsed,
                            hook,
                            worker.started + limits["timeout_seconds"],
                        )
                    except sqlite3.Error:
                        raise
                    except Exception as exc:
                        _error(
                            reg,
                            rid,
                            aid,
                            getattr(exc, "code", "NATIVE_VALIDATION_FAILED"),
                            exit_code,
                            elapsed,
                        )
                time.sleep(0.04)
        except (KeyboardInterrupt, sqlite3.Error) as exc:
            stop_all()
            # Re-read after rollback/ambiguous acknowledgement; never undo accepted tasks.
            with reg.db(True) as db:
                r = ledger.run(db, rid)
                if r["status"] == "running":
                    _recover(db, r, "INTERRUPTED")
                    r["status"] = "interrupted"
                    ledger.save_run(db, r)
                    ledger.event(db, rid, "interrupted")
            if not isinstance(exc, KeyboardInterrupt):
                raise
        finally:
            stop_all()
    return ledger.status(reg, rid)
