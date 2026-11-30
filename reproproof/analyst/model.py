"""Metered JSON requests through the existing model provider."""

import json
from contextvars import ContextVar
import time
from pathlib import Path

from ..planner import live_client, ModelCallError
from ..context_assembler import ContextAssembler, usage_cost
import os


subtask_owner = ContextVar("research_subtask_owner", default=None)


class BudgetError(ValueError):
    """The host declined this operation before it could obtain further evidence."""

    code = "budget_exhausted"


DEFAULTS = dict(
    search_requests=12,
    query_rounds=12,fulltext_acquisitions=12,provider_http_requests=240,
    papers_to_read=10,
    model_calls=80,
    total_tokens=200000,
    wall_time_seconds=1200,
    pilot_queries=20,
)
MAXIMUM = dict(
    search_requests=60,
    query_rounds=60,fulltext_acquisitions=60,provider_http_requests=1000,
    papers_to_read=30,
    model_calls=160,
    total_tokens=600000,
    wall_time_seconds=3600,
    pilot_queries=64,
)


def limits(raw):
    if not isinstance(raw, dict) or raw.keys() - DEFAULTS.keys():
        raise ValueError("Unknown research budget")
    result = {**DEFAULTS, **raw}
    if any(type(n) is not int or not 0 <= n <= MAXIMUM[k] for k, n in result.items()):
        raise ValueError("Research budget is outside its supported range")
    return result


class Meter:
    def __init__(self, profile, budget, factory=live_client):
        if profile not in ("local", "deepseek"):
            raise ValueError("Choose a configured local or deepseek model")
        self.profile = profile
        self.limit = limits(budget)
        self.factory = factory
        self.started = time.monotonic()
        self.calls = []
        self.denied_requests = []
        self.tokens = 0
        self.searches = 0
        self.search_rounds=0
        self.discovery_requests=0
        self.wire_requests=0
        self.fulltext_attempts=0
        self.provider_events=[]
        self.reads = 0
        self.window = int(os.environ.get("REPROPROOF_CONTEXT_BYTES", "64000"))
        self.assembler = ContextAssembler()

    def remaining(self):
        return self.limit["wall_time_seconds"] - (time.monotonic() - self.started)

    def consume(self, field, count=1):
        attr = {"search_requests": "searches", "papers_to_read": "reads"}[field]
        if count + getattr(self, attr) > self.limit[field] or self.remaining() < 1:
            raise BudgetError(field)
        setattr(self, attr, count + getattr(self, attr))

    def call(self, role, task, context, maximum=1800):
        try:
            return self._once(role, task, context, maximum)
        except ModelCallError as exc:
            if exc.code == "transport":
                # The tool is dispatched only after a complete model decision is accepted.
                return self._once(role + "/transport-retry", task, context, maximum)
            if exc.code == "context_overflow":
                return self._once(role + "/context-retry", task, context, maximum)
            if exc.code not in ("invalid_json","output_truncated","schema_error"):
                raise
            return self._once(
                role + "/format-repair",
                task
                + " Keep field values brief. Return compact valid JSON, no commentary.",
                context,
                min(7000, maximum * 2),
            )

    def _once(self, role, task, context, maximum):
        reasoning_room = 0
        if self.profile == "local":
            model_id = os.getenv("LOCAL_MODEL_NAME", "").lower()
            default = "2048" if "deepseek-r1" in model_id or "qwq" in model_id else "0"
            reasoning_room = int(os.getenv("REPROPROOF_LOCAL_REASONING_TOKENS", default))
            if not 0 <= reasoning_room <= 8192:
                raise ValueError("Local reasoning reserve must be between 0 and 8192 tokens")
            maximum = min(8192, maximum + reasoning_room)
        messages, assembly = self.assembler.assemble(
            task, context, self.window, maximum, compact=role.endswith("/context-retry")
        )
        available = self.limit["total_tokens"] - self.tokens
        quota = getattr(self, "quota", None)
        if quota is not None:
            available = min(available, quota.available_tokens())
        reserve = assembly["input_bytes_bound"]
        if available < reserve + maximum and available >= 256:
            # Repack optional history before asking the shared ledger to reserve a call.
            # The atomic reservation still decides admission under concurrent requests.
            output_room = min(maximum, max(128, available // 4))
            try:
                messages, assembly = self.assembler.assemble(
                    task, context, min(self.window, available), output_room, compact=True
                )
            except ValueError as exc:
                raise BudgetError(role) from exc
            assembly["admission_bound"] = available
            assembly["window_bound"] = self.window
            reserve = assembly["input_bytes_bound"]
            maximum = output_room
        cap = min(maximum, available - reserve)
        if (
            cap < 128
            or self.remaining() < 1
            or len(self.calls) >= self.limit["model_calls"]
        ):
            raise BudgetError(role)
        model, respond = self.factory(
            self.profile,
            max_tokens=cap,
            thinking=False,
            temperature=0.0,
            timeout_seconds=min(180 if reasoning_room else 75, int(self.remaining())),
        )
        row = dict(
            role=role,
            model=model,
            status="attempted",
            input_bytes_bound=reserve,
            output_cap=cap,
            requested_reasoning_reserve=reasoning_room,
        )
        if subtask_owner.get():
            row["subtask"] = subtask_owner.get()
        row["assembly"] = assembly
        self.calls.append(row)
        value = None
        start = time.monotonic()
        try:
            value = respond(messages)
            base=role.split("/",1)[0].split(".")[-1]
            valid=isinstance(value,dict)
            if valid and base=="locate_evidence":
                facts=value.get("facts")
                valid=isinstance(facts,list) and all(isinstance(f,dict) and isinstance(f.get("answer"),str) and
                    type(f.get("excerpt")) is int and isinstance(f.get("quote"),str) for f in facts)
            elif valid and base=="paper_query":valid=isinstance(value.get("query"),str) and bool(value["query"].strip())
            elif valid and base in {"bind_arguments","repair_arguments"}:valid=isinstance(value.get("arguments"),dict)
            if not valid:
                row["error"]="schema_error"
                exc=ModelCallError("Model object does not satisfy the role schema: "+base,"schema_error")
                exc.diagnostic={"category":"schema_error","response":json.dumps(value,ensure_ascii=False)[:12000]}
                raise exc
            row["status"] = "returned"
            return value
        except BudgetError:
            row["status"] = "admission_denied"
            self.calls.remove(row)
            self.denied_requests.append(row)
            raise
        finally:
            rec = (getattr(respond, "calls", []) or [{}])[-1]
            usage = rec.get("usage") or {}
            row.update(
                usage=usage,
                model=rec.get("model", model),
                seconds=round(time.monotonic() - start, 3),
                error=rec.get("error_code") or row.get("error"),parse_failure=rec.get("parse_failure"),finish_reason=rec.get("finish_reason"),
            )
            charged, basis = usage_cost(usage, reserve, value, cap)
            row.update(accounted_tokens=charged, accounting_basis=basis)
            if row["status"] == "admission_denied":
                row.update(accounted_tokens=0, accounting_basis="not_sent")
            else:
                self.tokens += charged

    def summary(self):
        return dict(
            profile=self.profile,
            temperature=0.0,
            calls=self.calls,
            model_calls=len(self.calls),
            denied_requests=len(self.denied_requests),
            charged_tokens=self.tokens,
            provider_tokens=sum(
                c.get("accounted_tokens", c.get("usage", {}).get("total_tokens", 0)) or 0
                for c in self.calls if c.get("accounting_basis", "provider") == "provider"
            ),
            estimated_tokens=sum(
                c.get("accounted_tokens", 0)
                for c in self.calls
                if c.get("accounting_basis") == "estimated_bytes"
            ),
            unknown_usage_calls=sum(c.get("accounting_basis") == "unknown" for c in self.calls),
            search_requests=self.searches,query_rounds=self.search_rounds,discovery_requests=self.discovery_requests,
            fulltext_attempts=self.fulltext_attempts,provider_http_requests=self.wire_requests,provider_events=self.provider_events,
            search_budget_unit="provider dispatch or online acquisition attempt; cache/cooldown skips are free",
            papers_read=self.reads,
            seconds=round(time.monotonic() - self.started, 3),
            limits=self.limit,
        )


def save(path, obj):
    from ..authoring_loop import save as atomic

    atomic(Path(path), obj)
