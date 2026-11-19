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
        m.calls.append(record)
        try:
            with m.quota.ticket(size + cap) as charge:
                charge["sent"] = True
                try:
                    return respond(messages)
                finally:
                    charge["tokens"] = (
                        (respond.calls or [{}])[-1].get("usage") or {}
                    ).get("total_tokens", size + cap)
        finally:
            source = (respond.calls or [{}])[-1]
            usage = source.get("usage") or {}
            record.update(
                usage=usage,
                seconds=time.monotonic() - start,
                model=source.get("model", model),
            )
            m.tokens += usage.get("total_tokens", size + cap)
            run.calls = respond.calls

    run.calls = []
    return model, run
