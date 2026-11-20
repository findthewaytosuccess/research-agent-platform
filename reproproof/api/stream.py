"""Bridge the synchronous model client to an asynchronous NDJSON response."""

import asyncio
import json
import threading
from contextvars import copy_context

from fastapi.responses import StreamingResponse

from ..chat_stream import bound, turn_events


def stream_turn(workbench, value):
    async def events():
        loop = asyncio.get_running_loop()
        frames = asyncio.Queue()
        disconnected = threading.Event()

        def emit(kind, **fields):
            if not disconnected.is_set():
                loop.call_soon_threadsafe(frames.put_nowait, {"event": kind, **fields})

        def produce():
            try:
                with bound(turn_events, emit):
                    receipt = workbench.conversation.turn(value)
                emit("done", receipt=receipt)
            except ValueError as exc:
                emit("error", error=str(exc)[:240])
            except Exception:
                emit("error", error="本轮未能完成，请重试。")

        # A disconnected reader releases its queue; an accepted turn still commits
        # to the configured chat store, so a retry with the same request ID gets the original answer.
        pending = loop.run_in_executor(None, copy_context().run, produce)
        try:
            yield json.dumps({"event": "start", "request_id": value["request_id"]}) + "\n"
            while True:
                frame = await frames.get()
                yield json.dumps(frame) + "\n"
                if frame["event"] in {"done", "error"}:
                    await pending
                    break
        finally:
            disconnected.set()

    return StreamingResponse(events(), media_type="application/x-ndjson; charset=utf-8")
