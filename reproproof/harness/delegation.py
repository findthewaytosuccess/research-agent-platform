"""Bounded evidence-reading subtask sharing the run's model and parent accounting."""

import hashlib
import json
from .reading import read


class ChildBudget:
    def __init__(self, parent, limit, diagnostic_path=None):
        self.parent = parent
        self.diagnostic_path=diagnostic_path
        self.limit = limit
        self.start = len(parent.calls)

    def consume(self, *args):
        return self.parent.consume(*args)

    def call(self, role, task, context, maximum):
        remaining = self.limit - (len(self.parent.calls) - self.start)
        if remaining <= 0:
            raise ValueError("Reading subtask request budget exhausted")
        # _once performs exactly one request. An optional format repair must fit both ledgers.
        from ..planner import ModelCallError

        try:
            return self.parent._once("literature." + role, task, context, maximum)
        except ModelCallError as exc:
            if self.diagnostic_path and getattr(exc,"diagnostic",None):
                self.diagnostic_path.write_text(json.dumps(exc.diagnostic,ensure_ascii=False),encoding="utf8")
            if remaining < 2 or exc.code not in ("invalid_json", "output_truncated","schema_error"):
                raise
            return self.parent._once(
                "literature." + role + "/repair",
                task + " Repair structure only. Return exactly one JSON object of the requested schema. No Markdown or final-answer line.",
                context,
                maximum,
            )


def delegate_read(paper, goal, focus, meter, reg, attempt, previous):
    from ..analyst.model import Meter, subtask_owner

    child = (
        ChildBudget(meter,2,attempt/("reader-"+hashlib.sha256(paper["id"].encode()).hexdigest()[:16]+".failure.json") if paper.get("public") else None)
        if isinstance(meter, Meter) and "call" not in vars(meter)
        else meter
    )
    start = len(meter.calls)
    name = "reading-" + hashlib.sha256(paper["id"].encode()).hexdigest()[:20]
    key = f"{attempt.name}/{name}"
    token = subtask_owner.set(key)
    try:
        card = read(paper, goal, focus, child, reg, attempt, previous)
    finally:
        subtask_owner.reset(token)
    calls = [c for c in meter.calls[start:] if c.get("subtask") == key]
    refs = sorted({v["artifact_ref"] for v in card["facts"].values()})
    report = dict(
        goal=focus,
        paper=paper["id"],
        source_sha256=card["sha256"],
        facts=card["facts"],
        missing=card["unknown"],
        parent_state_version=getattr(meter, "conversation_state", {}).get(
            "state_version"
        ),
        subtask=key,
        model_calls=len(calls),
        provider_tokens=sum(c.get("accounted_tokens", 0) for c in calls if c.get("accounting_basis") == "provider"),
        estimated_tokens=sum(c.get("accounted_tokens", 0) for c in calls if c.get("accounting_basis") == "estimated_bytes"),
        budget_calls=2,
    )
    path = attempt / (name + ".json")
    path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf8")
    card["reading_task_ref"] = reg.register(path, name, deps=refs)["record"]["ref"]
    return card
