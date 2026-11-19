"""Shared CLI contract. Import tool implementations only when a command is run."""

from pathlib import Path

OPTIONS = {
    "artifact-init": (),
    "artifact-register-plan": ("plan",),
    "artifact-register": ("key", "file", "plan-ref?", "depends-on*"),
    "artifact-show": ("ref",),
    "artifact-list": ("key?",),
    "artifact-check": ("ref",),
    "evidence-register": ("spec",),
    "evidence-show": ("evidence-id",),
    "evidence-check": ("evidence-id",),
    "evidence-import-rag": ("rag-db", "store-key", "document-id", "version-id", "chunk-id"),
    "artifact-lineage": ("ref", "max-depth?", "limit?"),
    "workflow-create": ("binding", "request-key"),
    "workflow-start": ("run-id",),
    "workflow-resume": ("run-id",),
    "workflow-status": ("run-id",),
    "workflow-list": ("limit?", "before-seq?"),
    "workflow-events": ("run-id", "after-seq?", "limit?"),
    "workflow-cancel": ("run-id",),
    "workflow-export": ("run-id", "out"),
}


def add_commands(commands):
    for name, options in OPTIONS.items():
        sub = commands.add_parser(name, allow_abbrev=False, help="本地科研运行时 · " + name)
        sub.add_argument("--registry", required=True, type=Path)
        sub.add_argument("--project-id", required=True)
        for item in options:
            field = item.rstrip("?*")
            sub.add_argument(
                "--" + field,
                required=field == item,
                action="append" if item.endswith("*") else "store",
                type=int if field in ("limit", "max-depth", "after-seq", "before-seq") else str,
            )


def execute(a):
    import json
    from . import evidence, ledger, queries
    from .contracts import Fault, MIB, fields, integer, parse, require, stable
    from .store import Registry

    op = a.command
    try:
        reg = Registry(a.registry, a.project_id)
        if op == "artifact-init":
            return reg.init(), 0
        if op == "artifact-register-plan":
            return reg.register(a.plan), 0
        if op == "artifact-register":
            return reg.register(a.file, a.key, a.plan_ref, a.depends_on or []), 0
        if op == "workflow-create":
            return ledger.create(reg, a.binding, a.request_key), 0
        if op == "workflow-status":
            return ledger.status(reg, a.run_id), 0
        if op == "workflow-cancel":
            return ledger.cancel(reg, a.run_id), 0
        if op in ("workflow-start", "workflow-resume"):
            from .scheduler import schedule

            r = schedule(reg, a.run_id, resume=op == "workflow-resume")
            return r, int(r["status"] != "succeeded")
        if op == "workflow-export":
            return queries.export(reg, a.run_id, a.out), 0
        if op == "artifact-lineage":
            return (
                queries.lineage(
                    reg, a.ref, 8 if a.max_depth is None else a.max_depth, 200 if a.limit is None else a.limit
                ),
                0,
            )
        if op == "workflow-list":
            return queries.page(reg, cursor=a.before_seq, limit=50 if a.limit is None else a.limit), 0
        if op == "workflow-events":
            return queries.page(reg, a.run_id, a.after_seq, 200 if a.limit is None else a.limit), 0
        if op == "evidence-import-rag":
            return evidence.import_rag(reg, a.rag_db, a.store_key, a.document_id, a.version_id, a.chunk_id), 0
        with reg.db() as db:
            if op == "artifact-show":
                record = reg.record(db, a.ref)
                return dict(record=record, snapshot_path=str(reg.path(record))), 0
            if op == "artifact-list":
                rows = (
                    db.execute("SELECT record FROM artifacts ORDER BY key,version")
                    if a.key is None
                    else db.execute("SELECT record FROM artifacts WHERE key=? ORDER BY version", (a.key,))
                )
                return dict(project_id=reg.project, records=[json.loads(row[0]) for row in rows]), 0
            if op == "artifact-check":
                r = reg.check(db, a.ref)
                return r, int(not r["integrity_ok"])
            if op == "evidence-show":
                return dict(project_id=reg.project, evidence=evidence.show(db, a.evidence_id)), 0
            if op == "evidence-check":
                r = evidence.check(reg, db, a.evidence_id)
                return r, int(not (r["integrity_ok"] and r["locator_ok"]))
        if op == "evidence-register":
            s = parse(stable(a.spec, MIB, reg.root)[0], MIB)
            fields(s, "evidence_schema_version artifact_ref selector", "EVIDENCE_LOCATION_MISMATCH")
            require(integer(s["evidence_schema_version"], 1, 1), "EVIDENCE_LOCATION_MISMATCH")
            with reg.db(True) as db:
                return evidence.register(reg, db, s["artifact_ref"], s["selector"]), 0
        raise Fault("INVALID_COMMAND")
    except Fault:
        raise
    except Exception:
        raise Fault("STORAGE_ERROR") from None
