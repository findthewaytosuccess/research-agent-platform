"""Charge legacy model operations to the initiating conversation's research allocation."""

from contextvars import ContextVar
from contextlib import contextmanager
import json, time

active = ContextVar("legacy_conversation_meter", default=None)


@contextmanager
def bind(meter):
    token = active.set(meter)
    try:
        yield
    finally:
        active.reset(token)


def client(make, provider, kwargs):
    m = active.get()
    if m is None:
        return make(provider, **kwargs)
    cap = kwargs.get("max_tokens", 1200)
    model, respond = make(provider, **kwargs)

    def run(messages):
        size = len(json.dumps(messages, ensure_ascii=False).encode()) + 160
        if (
            len(m.calls) >= m.limit["model_calls"]
            or size + cap > m.limit["total_tokens"] - m.tokens
            or size + cap > m.window
            or m.remaining() < 1
        ):
            raise ValueError("研究任务已达到会话预算")
        start = time.monotonic()
        record = dict(role="legacy.research", model=model, input_bytes_bound=size)
        from .context_assembler import usage_cost
        result=None
        m.calls.append(record)
        try:
            with m.quota.ticket(size + cap,size) as charge:
                charge["sent"] = True
                try:
                    result=respond(messages)
                    return result
                finally:
                    charge["tokens"],_=usage_cost((respond.calls or [{}])[-1].get("usage") or {},size,result)
        finally:
            source = (respond.calls or [{}])[-1]
            usage = source.get("usage") or {}
            record.update(
                usage=usage,
                seconds=time.monotonic() - start,
                model=source.get("model", model),
            )
            cost,basis=usage_cost(usage,size,result)
            record.update(accounted_tokens=cost,accounting_basis=basis)
            m.tokens+=cost
            run.calls = respond.calls

    run.calls = []
    return model, run
