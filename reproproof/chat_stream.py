"""Stream only the user-facing reply field of a conversational model call."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re

turn_events = ContextVar("turn_events", default=None)
reply_preview = ContextVar("reply_preview", default=None)
_decoder = json.JSONDecoder()
_string_prefix = re.compile(r'"((?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*)')


@contextmanager
def bound(variable, value):
    token = variable.set(value)
    try:
        yield
    finally:
        variable.reset(token)


def visible_reply(raw, needs_action):
    """Inspect complete top-level members and the decodable prefix of an open reply."""
    text = raw.lstrip()
    if not text.startswith("{"):
        return ""
    pos = 1
    action = None
    reply = ""
    try:
        while True:
            pos += len(text[pos:]) - len(text[pos:].lstrip())
            key, pos = _decoder.raw_decode(text, pos)
            rest = text[pos:].lstrip()
            if not rest.startswith(":"):
                break
            pos = len(text) - len(rest[1:].lstrip())
            if key == "reply":
                match = _string_prefix.match(text, pos)
                if match:
                    reply = json.loads('"' + match[1] + '"')
                    if reply and 0xD800 <= ord(reply[-1]) <= 0xDBFF:
                        reply = reply[:-1]
            value, pos = _decoder.raw_decode(text, pos)
            if key == "action":
                action = value
            rest = text[pos:].lstrip()
            if not rest.startswith(","):
                break
            pos = len(text) - len(rest[1:])
    except (ValueError, IndexError):
        pass
    return reply if not needs_action or action in ("respond", "clarify") else ""


def read_completion(response, emit, needs_action, limit):
    """Consume OpenAI-compatible SSE, returning a normal completion for final validation."""
    from .planner import ModelCallError
    raw = shown = ""
    model = usage = finish = None
    size = 0
    while True:
        line = response.readline(limit + 1)
        if not line:
            if finish is None:
                raise ModelCallError("provider stream interrupted", "transport")
            break
        size += len(line)
        if size > limit:
            raise ModelCallError("provider stream exceeded the byte limit", "response_limit")
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            break
        try:
            chunk = json.loads(payload)
            if chunk.get("error"):
                raise ModelCallError("provider stream returned an error", "transport")
            model = chunk.get("model") or model
            usage = chunk.get("usage") or usage
            for choice in chunk.get("choices", []):
                if choice.get("index", 0) != 0:
                    continue
                raw += (choice.get("delta") or {}).get("content") or ""
                finish = choice.get("finish_reason") or finish
        except (ValueError, TypeError, AttributeError) as exc:
            if isinstance(exc, ModelCallError):
                raise
            raise ModelCallError("invalid provider stream", "transport") from exc
        visible = visible_reply(raw, needs_action)
        if visible.startswith(shown) and len(visible) > len(shown):
            emit("delta", text=visible[len(shown):])
            shown = visible
    return {"model": model, "usage": usage, "choices": [
        {"message": {"content": raw}, "finish_reason": finish}
    ]}
