"""Read-only ledger views, backwards provenance traversal and verified export."""

from collections import deque
import json
import os
from . import bundles, ledger
from .contracts import canonical, integer, parse, require, safe_path, sha, unprotected


def page(reg, rid=None, cursor=None, limit=50):
    require(
        integer(limit, 1, 500 if rid else 200) and (cursor is None or integer(cursor, 0, 2**63 - 1)),
        "INVALID_REFERENCE",
    )
    with reg.db() as db:
        if rid:
            ledger.run(db, rid)
            rows = db.execute(
                "SELECT seq,data FROM events WHERE run=? AND seq>? ORDER BY seq LIMIT ?",
                (rid, cursor or 0, limit + 1),
            ).fetchall()
            return dict(
                project_id=reg.project,
                run_id=rid,
                events=[json.loads(v[1]) for v in rows[:limit]],
                next_after_seq=rows[limit - 1][0] if len(rows) > limit else None,
            )
        rows = db.execute(
            "SELECT seq,data FROM runs WHERE seq<? ORDER BY seq DESC LIMIT ?",
            (2**63 - 1 if cursor is None else cursor, limit + 1),
        ).fetchall()
        items = []
        for seq, data in rows[:limit]:
            r = json.loads(data)
            items.append(
                dict(seq=seq, **{k: r[k] for k in ("run_id", "request_key", "status", "created_at")})
            )
        return dict(
            project_id=reg.project,
            runs=items,
            next_before_seq=rows[limit - 1][0] if len(rows) > limit else None,
        )


def lineage(reg, reference, depth, limit):
    require(integer(depth, 1, 20) and integer(limit, 1, 500), "INVALID_REFERENCE")
    with reg.db() as db:
        reg.record(db, reference)
        nodes = {reference: "artifact"}
        edges = set()
        queue = deque([(reference, 0)])
        cut = False
        while queue:
            n, level = queue.popleft()
            kind = nodes[n]
            adj = []
            if kind == "artifact":
                r = reg.record(db, n)
                adj.extend((d, "artifact", "declared_dependency") for d in r["declared_dependencies"])
                if r["plan_ref"]:
                    adj.append((r["plan_ref"], "artifact", "plan_association"))
                for row in db.execute(
                    "SELECT p.attempt FROM outputs o JOIN productions p USING(run,task) WHERE o.ref=?", (n,)
                ):
                    adj.append((row[0], "production", "runtime_output"))
                for row in db.execute("SELECT id FROM evidence WHERE artifact=?", (n,)):
                    adj.append((row[0], "evidence", "evidence_locator"))
            elif kind == "production":
                p = json.loads(db.execute("SELECT data FROM productions WHERE attempt=?", (n,)).fetchone()[0])
                adj.extend((ref, "artifact", "runtime_input") for ref in p["inputs"].values())
                adj.extend(
                    (row[0], "claim", "runtime_claim")
                    for row in db.execute("SELECT id FROM claims WHERE attempt=?", (n,))
                )
            elif kind == "claim":
                adj.extend(
                    (row[0], "evidence", "claim_citation")
                    for row in db.execute("SELECT evidence FROM links WHERE claim=?", (n,))
                )
            else:
                a = db.execute("SELECT artifact FROM evidence WHERE id=?", (n,)).fetchone()
                adj.append((a[0], "artifact", "evidence_locator"))
            for dest, k, relation in sorted(set(adj)):
                if level >= depth or (dest not in nodes and len(nodes) >= limit):
                    cut = True
                    continue
                if dest not in nodes:
                    nodes[dest] = k
                    queue.append((dest, level + 1))
                source, target = (
                    (dest, n) if relation == "evidence_locator" and kind == "artifact" else (n, dest)
                )
                edges.add((source, target, relation))
        return dict(
            project_id=reg.project,
            root_ref=reference,
            nodes=[dict(id=n, type=k) for n, k in sorted(nodes.items())],
            edges=[dict(source=s, target=t, type=k) for s, t, k in sorted(edges)],
            truncated=cut,
        )


def export(reg, rid, out):
    dest = unprotected(out)
    require(not dest.is_relative_to(reg.root), "UNSAFE_PATH")
    require(not os.path.lexists(dest), "OUTPUT_EXISTS")
    with reg.db() as db:
        r = ledger.run(db, rid)
        tasks = ledger.tasks(db, rid)
        exports = {"plan.json": r["plan_ref"], "binding.json": r["binding_ref"]}
        pending = [r["plan_ref"], r["binding_ref"], *r["input_refs"]]
        records = {}
        images = {}
        reports = []
        eids = set()
        for t in tasks:
            for port, reference in t["outputs"].items():
                pending.append(reference)
                if port in ("report", "claims", "evidence_index", "summary"):
                    name = reg.record(db, reference)["source_name"]
                    if name in exports:
                        name = t["task_id"] + "-" + name
                    exports[name] = reference
                    if port == "report":
                        figure_task = r["bindings"][t["task_id"]]["inputs"]["figure"]["task_id"]
                        reports.append((reference, figure_task))
                if port == "excerpts":
                    eids.update(e["evidence_id"] for e in parse(reg.read(db, reference)))
                if port == "figure":
                    fig = parse(reg.read(db, reference))
                    _, m = bundles.members(reg, db, fig["bundle_ref"], "reproproof.paper_figures")
                    for ext in ("png", "pdf", "svg"):
                        name = t["task_id"] + "-figure." + ext
                        exports[name] = m[fig["native_candidate_id"] + "/figure." + ext]
                        images.setdefault(t["task_id"], []).append(name)
        while pending:
            reference = pending.pop()
            if reference in records:
                continue
            record = reg.record(db, reference)
            reg.read(db, reference)
            records[reference] = record
            pending.extend(record["declared_dependencies"])
            if record["plan_ref"]:
                pending.append(record["plan_ref"])
        # Exact originals are separate from the convenience rendering.
        for reference, record in records.items():
            exports["objects/" + record["sha256"]] = reference
        claims = [
            json.loads(v[0]) for v in db.execute("SELECT data FROM claims WHERE run=? ORDER BY rowid", (rid,))
        ]
        links = [
            dict(claim_id=v[0], evidence_id=v[1], relation=v[2])
            for v in db.execute(
                "SELECT l.* FROM links l JOIN claims c ON c.id=l.claim WHERE c.run=? ORDER BY l.rowid", (rid,)
            )
        ]
        from .evidence import show

        eids.update(link["evidence_id"] for link in links)
        es = [show(db, eid) for eid in sorted(eids)]
        extra = {
            "sources.json": canonical(
                dict(
                    artifacts=records,
                    evidence=es,
                    claims=claims,
                    links=links,
                    productions=[
                        json.loads(v[0])
                        for v in db.execute("SELECT data FROM productions WHERE run=? ORDER BY rowid", (rid,))
                    ],
                )
            )
        }
        if reports:
            text = ["# 工作流报告 · 展示副本"]
            for reference, figure_task in reports:
                text.extend(["正式报告 " + reference, reg.read(db, reference).decode()])
                text.extend("[图稿 " + name + "](" + name + ")" for name in images[figure_task])
            extra["report-view.md"] = "\n\n".join(text).encode()
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            dest.mkdir()
        except FileExistsError:
            from .contracts import Fault

            raise Fault("OUTPUT_EXISTS") from None
        hashes = {}
        for name, reference in exports.items():
            path = safe_path(dest / name)
            path.parent.mkdir(exist_ok=True)
            data = reg.read(db, reference)
            with path.open("xb") as f:
                f.write(data)
            hashes[name] = sha(data)
        for name, data in extra.items():
            with (dest / name).open("xb") as f:
                f.write(data)
            hashes[name] = sha(data)
        manifest = canonical(
            dict(
                project_id=reg.project,
                run_id=rid,
                status=r["status"],
                complete=r["status"] == "succeeded",
                terminal=r["status"] in ("failed", "cancelled", "succeeded"),
                files=hashes,
                artifact_refs=exports,
                evidence_ids=[e["evidence_id"] for e in es],
                tasks=tasks,
            )
        )
        with (dest / "manifest.json").open("xb") as f:
            f.write(manifest)
    return dict(
        project_id=reg.project,
        run_id=rid,
        out=str(dest),
        files=sorted([*hashes, "manifest.json"]),
        manifest_sha256=sha(manifest),
    )
