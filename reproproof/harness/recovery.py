"""Resume at an accepted action boundary in the original revision and registry."""

import re
import sqlite3
import time
from contextlib import closing

from ..analyst import service
from ..analyst.model import save
from ..research_runtime.store import Registry
from .loop import execute


def resume(root, sid, revision, request_id, meter, progress):
    if not re.fullmatch(r"rev-[a-f0-9]{12}", revision):
        raise ValueError("Invalid revision")
    folder = service._root(root, sid)
    dest = folder / revision
    with closing(sqlite3.connect(folder / "revision-lock.sqlite", timeout=0.5)) as db:
        db.execute("BEGIN IMMEDIATE")
        cp = service.load(dest / "harness-checkpoint.json")
        state = cp["state"]
        req = state["request"]
        if (
            state["session_id"] != sid
            or state["revision"] != revision
            or req.get("conversation_state", {}).get("request_id") != request_id
        ):
            raise ValueError("Checkpoint belongs to another request")
        if (dest / "research_summary.json").is_file():
            return service.load(dest / "research_summary.json")
        if (dest / "experiment" / f"step-{cp['next_step']:02d}").exists():
            raise ValueError(
                "Uncommitted next action; inspect the existing attempt before continuing"
            )
        if (dest / "request.json").exists():
            raise ValueError("Publication interrupted; inspect registered artifacts")
        reg = Registry(folder / "registry", "analyst-" + sid)
        with reg.db() as ledger:
            for r in cp["records"]:
                if r.get("ref"):
                    reg.read(ledger, r["ref"])
        if (
            state["parent"]
            and service.load(folder / "latest.json")["revision"] != state["parent"]
        ):
            raise ValueError("A newer revision has been published")
        prior = (
            service.load(folder / state["parent"] / "research_summary.json")
            if state["parent"]
            else None
        )
        pool = service.load(dest / "checkpoint-materials.json")
        usage = cp["usage"]
        meter.calls[:] = usage["calls"]
        meter.tokens = usage["charged_tokens"]
        meter.reads = usage["papers_read"]
        meter.searches = usage["search_requests"]
        meter.search_rounds=usage.get("query_rounds",0)
        meter.discovery_requests=usage.get("discovery_requests",0)
        meter.fulltext_attempts=usage.get("fulltext_attempts",0)
        meter.wire_requests=usage.get("provider_http_requests",0)
        meter.provider_events=list(usage.get("provider_events",[]))
        meter.started -= usage["seconds"] + max(0, time.time() - cp["saved_at"])
        if meter.remaining() < 1:
            raise ValueError("Original research deadline expired")

        def action(kind, gap, inputs, expected, actual, reason):
            event = dict(
                action=kind,
                subquestion=gap,
                inputs=inputs,
                expected=expected,
                gained=actual,
                reason=reason,
            )
            state["actions"].append(event)
            save(dest / "progress.json", state["actions"])
            if progress:
                progress(event)

        if (dest / "progress.json").exists():
            state["actions"] = service.load(dest / "progress.json")
        action(
            "resume",
            "继续已接受的研究步骤",
            [r["ref"] for r in cp["records"] if r.get("ref")],
            "恢复原版本",
            cp["next_step"],
            "已核对登记观察",
        )
        execute(req, root, state, dest, reg, pool, meter, action, prior, checkpoint=cp)
        state["report"] = str(dest / "research_report.md")
        service.project(state)
        return service._publish(state, folder, dest, reg, pool)
