"""Resume an interrupted professional handoff using its original scoped inputs and budget."""

import json
import re
import time
from ..analyst.service import _root
from ..analyst.materials import resolve
from ..analyst.model import Meter
from ..harness.catalog import Catalog
from ..research_runtime.store import Registry
from .tasks import delegate


def resume(root, sid, revision, step, meter_factory=Meter):
    if not re.fullmatch(r"rev-[a-f0-9]{12}", revision) or not re.fullmatch(
        r"step-\d{2,3}", step
    ):
        raise ValueError("Invalid handoff identity")
    session = _root(root, sid)
    attempt = session / revision / "experiment" / step
    if (attempt / "task-result.json").exists():
        return json.loads((attempt / "task-result.json").read_bytes())
    c = json.loads((attempt / "task-context.json").read_bytes())
    cat = Catalog(root)
    meta = next(
        (v for v in cat.datasets().values() if v["sha256"] == c["meta_sha256"]), None
    )
    cap = next(
        (
            v
            for v in cat.entries().values()
            if v.get("version") == c["capability_version"]
            and v.get("task", {}).get("name") == c["task_name"]
        ),
        None,
    )
    if not cap or not meta:
        raise ValueError(
            "Original package or dataset unavailable; create a new version"
        )
    meter = meter_factory(c["profile"], c["limits"])
    meter.conversation_state=c.get("research_state",{})
    meter.limit.update({k:min(v,meter.limit[k]) for k,v in c["limits"].items()})
    snap = c["budget_at_start"]
    for p in sorted(
        attempt.glob("handoff/v*/budget-checkpoint.json"),
        key=lambda p: p.stat().st_mtime,
    ):
        val = json.loads(p.read_bytes())
        if val["model_calls"] >= snap["model_calls"]:
            snap = val
    meter.calls = list(snap["calls"])
    meter.tokens = snap["charged_tokens"]
    meter.searches = snap["search_requests"]
    meter.reads = snap["papers_read"]
    meter.started -= (
        max(0, time.time() - c["started_at"]) + c["budget_at_start"]["seconds"]
    )
    if meter.remaining() < 5:
        raise ValueError(
            "Original wall-time budget expired; start a new research revision"
        )
    papers = [resolve(k, root, meter.profile) for k in c["materials"]]
    return delegate(
        cap,
        c["arguments"],
        cat.rows(meta),
        meta,
        papers,
        c["goal"],
        Registry(session / "registry", "analyst-" + sid),
        attempt,
        meter,
        sid,
        c["review"],
        session / "pause.request",
    )
