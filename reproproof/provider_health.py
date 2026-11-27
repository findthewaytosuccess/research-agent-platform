"""Shared health, in-flight limits and scoped public-metadata caches for scholarly discovery."""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid
import weakref


def retry_seconds(value):
    if value is None:
        return 0
    try:
        return max(0, float(value))
    except (ValueError, TypeError):
        try:
            return max(
                0,
                (
                    parsedate_to_datetime(str(value)) - datetime.now(timezone.utc)
                ).total_seconds(),
            )
        except (ValueError, TypeError, OverflowError):
            return 0


class Deferred(ValueError):
    def __init__(self, status, wait):
        super().__init__(
            f"Scholarly provider deferred ({status}); retry after {wait:.1f}s"
        )
        self.status = status
        self.retry_after = wait
        self.sent = False


class Gateway:
    def __init__(self, path=None, clock=time.time):
        self.clock = clock
        self.lock = threading.RLock()
        self.cache = OrderedDict()
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(
            str(path or ":memory:"),
            timeout=10,
            check_same_thread=False,
            isolation_level=None,
        )
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS health(provider TEXT PRIMARY KEY,failures INT,until_at REAL,status TEXT);"
            "CREATE TABLE IF NOT EXISTS leases(id TEXT PRIMARY KEY,provider TEXT,expires REAL);"
            "CREATE TABLE IF NOT EXISTS dispatch(provider TEXT PRIMARY KEY,next_at REAL);"
        )

    @contextmanager
    def transaction(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.rollback()
                raise
            else:
                self.db.commit()

    def rank(self, names):
        with self.lock:
            states = {
                r[0]: r[1:]
                for r in self.db.execute(
                    "SELECT provider,until_at,failures FROM health"
                )
            }
        return sorted(
            names,
            key=lambda p: (
                states.get(p, (0, 0))[0] > self.clock(),
                states.get(p, (0, 0))[1],
            ),
        )

    def query(
        self, name, query, limit, transport, *, scope="", before_send=None, timeout=25
    ):
        key = (
            scope,
            name,
            hashlib.sha256(query.strip().casefold().encode()).hexdigest(),
            limit,
        )
        now = self.clock()
        deadline = time.monotonic() + max(0, timeout)
        lease = uuid.uuid4().hex
        with self.lock:
            item = self.cache.get(key)
            if item and now < item[0]:
                self.cache.move_to_end(key)
                return deepcopy(item[1]), "cache"
        while True:
            now = self.clock()
            with self.transaction() as db:
                db.execute("DELETE FROM leases WHERE expires<=?", (now,))
                state = db.execute(
                    "SELECT failures,until_at,status FROM health WHERE provider=?",
                    (name,),
                ).fetchone() or (0, 0, "ok")
                if now < state[1]:
                    raise Deferred(state[2], state[1] - now)
                busy = db.execute(
                    "SELECT count(*) FROM leases WHERE provider=?", (name,)
                ).fetchone()[0]
                next_at = db.execute(
                    "SELECT next_at FROM dispatch WHERE provider=?", (name,)
                ).fetchone()
                if busy < (1 if state[1] else 2) and (not next_at or next_at[0] <= now):
                    spacing = {
                        "arxiv": 3.05,
                        "openalex": 0.2,
                        "crossref": 0.1,
                        "europepmc": 0.1,
                    }.get(name, 0)
                    db.execute(
                        "INSERT OR REPLACE INTO dispatch VALUES(?,?)",
                        (name, now + spacing),
                    )
                    db.execute(
                        "INSERT INTO leases VALUES(?,?,?)",
                        (lease, name, now + max(timeout + 10, 90)),
                    )
                    break
            if time.monotonic() >= deadline:
                raise Deferred("provider_busy", 0)
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        sent = False
        try:
            if before_send:
                before_send()
            sent = True
            rows = transport(name, query, limit)
        except (ValueError, OSError) as exc:
            status = getattr(
                exc,
                "status",
                "connection_error" if isinstance(exc, OSError) else "invalid_response",
            )
            if sent and status in {
                "rate_limited",
                "connection_error",
                "timeout",
                "access_denied",
                "auth_required",
            }:
                with self.transaction() as db:
                    old = db.execute(
                        "SELECT failures,until_at FROM health WHERE provider=?", (name,)
                    ).fetchone() or (0, 0)
                    failures = old[0] + 1
                    delay = max(
                        float(getattr(exc, "retry_after", 0) or 0),
                        30
                        if status == "rate_limited"
                        else 30
                        if status in {"auth_required", "access_denied"}
                        else min(60, 2 ** min(failures, 6))
                        if failures >= 2
                        else 0,
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO health VALUES(?,?,?,?)",
                        (
                            name,
                            failures,
                            max(old[1], self.clock() + delay if delay else 0),
                            status,
                        ),
                    )
            raise
        else:
            with self.transaction() as db:
                # A concurrent success cannot cancel a newer server cooldown.
                db.execute(
                    "DELETE FROM health WHERE provider=? AND until_at<=?",
                    (name, self.clock()),
                )
            with self.lock:
                self.cache[key] = (self.clock() + (300 if rows else 30), deepcopy(rows))
                while len(self.cache) > 128:
                    self.cache.popitem(last=False)
            return rows, "provider"
        finally:
            with self.transaction() as db:
                db.execute("DELETE FROM leases WHERE id=?", (lease,))


_wire_meter = ContextVar("scholarly_wire_meter", default=None)


@contextmanager
def measured(meter):
    token = _wire_meter.set(meter)
    try:
        yield
    finally:
        _wire_meter.reset(token)


def outbound():
    meter = _wire_meter.get()
    if meter is not None:
        if getattr(meter, "wire_requests", 0) >= meter.limit.get(
            "provider_http_requests", 10000
        ):
            from .analyst.model import BudgetError

            raise BudgetError("provider_http_requests")
        meter.wire_requests = getattr(meter, "wire_requests", 0) + 1


_gateways = weakref.WeakKeyDictionary()
_guard = threading.Lock()


def gateway(transport):
    path = os.getenv("REPROPROOF_PROVIDER_HEALTH_DB") or None
    with _guard:
        entries = _gateways.setdefault(transport, {})
        if path not in entries:
            entries[path] = Gateway(path)
        return entries[path]


def scope():
    from .auth.access import active_access

    access = active_access.get()
    return getattr(access, "principal_id", None) or (
        str(id(access)) if access else "anonymous"
    )
