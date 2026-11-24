"""Shared transactional reservations and per-call settlement for model and Pi runs."""

from contextlib import contextmanager
import os
from uuid import uuid4
from .analyst.model import BudgetError


class Quota:
    def __init__(self, memory, chat, owner, calls, tokens):
        self.mem = memory
        self.chat = chat
        self.owner = owner
        self.calls = calls
        self.tokens = tokens

    def totals(self, db):
        spent = db.execute(
            "SELECT COALESCE(SUM(calls),0),COALESCE(SUM(tokens),0) FROM cm_charge WHERE chat=?",
            (self.chat,),
        ).fetchone()
        held = db.execute(
            "SELECT COALESCE(SUM(cap),0),COALESCE(SUM(tokens),0) FROM cm_reserve WHERE chat=?",
            (self.chat,),
        ).fetchone()
        return spent[0] + held[0], spent[1] + held[1]

    def _reconcile(self, db):
        from .chat_store import _now
        from .conversation_recovery import alive
        from .conversation_store import dump

        db.execute(
            "CREATE TABLE IF NOT EXISTS cm_inflight_detail(ticket TEXT PRIMARY KEY,pid INTEGER,run TEXT,input_bound INTEGER)"
        )
        held = db.execute(
            """SELECT r.owner,d.pid,d.run,r.cap,r.tokens FROM cm_reserve r JOIN cm_inflight_detail d
                             ON r.owner=d.ticket WHERE r.chat=?""",
            (self.chat,),
        ).fetchall()
        for ticket, pid, run, calls, tokens in held:
            if alive(pid):
                continue
            db.execute(
                "INSERT OR IGNORE INTO cm_charge VALUES(?,?,?,?,?)",
                (self.chat, ticket, run, calls, tokens),
            )
            db.execute(
                "INSERT INTO cm_event(chat,owner,kind,at,payload) VALUES(?,?,?,?,?)",
                (
                    self.chat,
                    run,
                    "model",
                    _now(),
                    dump(
                        dict(
                            basis="unknown",
                            actual=None,
                            accounted=tokens,
                            allocation=ticket,
                            reason="owner_exited_before_receipt",
                        )
                    ),
                ),
            )
            db.execute(
                "DELETE FROM cm_reserve WHERE chat=? AND owner=?", (self.chat, ticket)
            )
            db.execute("DELETE FROM cm_inflight_detail WHERE ticket=?", (ticket,))

    def available_tokens(self):
        with self.mem.db(True) as db:
            self._reconcile(db)
            _, held_and_spent = self.totals(db)
        return max(0, self.tokens - held_and_spent)

    @contextmanager
    def ticket(self, upper, input_bound=None):
        from .analyst.model import subtask_owner

        subtask = subtask_owner.get()
        owner = f"{self.owner}/{subtask}" if subtask else self.owner
        key = uuid4().hex
        with self.mem.db(True) as db:
            self._reconcile(db)
            c, t = self.totals(db)
            if c >= self.calls or t + upper > self.tokens:
                raise BudgetError("本会话剩余模型预算不足")
            db.execute(
                "INSERT INTO cm_reserve VALUES(?,?,1,?)", (self.chat, key, upper)
            )
            db.execute(
                "INSERT INTO cm_inflight_detail VALUES(?,?,?,?)",
                (key, os.getpid(), owner, input_bound or 0),
            )
        actual = {"tokens": input_bound or 0, "sent": False}
        try:
            yield actual
        finally:
            with self.mem.db(True) as db:
                db.execute(
                    "DELETE FROM cm_reserve WHERE chat=? AND owner=?", (self.chat, key)
                )
                db.execute("DELETE FROM cm_inflight_detail WHERE ticket=?", (key,))
                if actual["sent"]:
                    db.execute(
                        "INSERT INTO cm_charge VALUES(?,?,?,1,?)",
                        (self.chat, key, owner, actual["tokens"]),
                    )

    def external_allocation(self, key, max_calls, max_tokens):
        """Hold shared capacity before an opaque Pi process can send its first prompt."""
        with self.mem.db(True) as db:
            self._reconcile(db)
            c, t = self.totals(db)
            calls, tokens = (
                min(max_calls, self.calls - c),
                min(max_tokens, self.tokens - t),
            )
            if min(calls, tokens) <= 0:
                raise BudgetError("Pi 任务剩余共享额度不足")
            db.execute(
                "INSERT INTO cm_reserve VALUES(?,?,?,?)",
                (self.chat, key, calls, tokens),
            )
            db.execute(
                "INSERT INTO cm_inflight_detail VALUES(?,?,?,?)",
                (key, os.getpid(), self.owner, 0),
            )
        return calls, tokens

    def external_receipt(self, key, receipt, measured):
        """Atomically replace the child's share of a reservation with one charge."""
        from .chat_store import _now
        from .conversation_store import dump

        with self.mem.db(True) as db:
            if db.execute(
                "SELECT 1 FROM cm_charge WHERE chat=? AND call_id=?",
                (self.chat, receipt),
            ).fetchone():
                return
            held = db.execute(
                "SELECT cap,tokens FROM cm_reserve WHERE chat=? AND owner=?",
                (self.chat, key),
            ).fetchone()
            if held is None:
                raise BudgetError("Missing Pi allocation")
            actual = measured if type(measured) is int and measured >= 0 else None
            charged = held[1] if actual is None else actual
            db.execute(
                "UPDATE cm_reserve SET cap=?,tokens=? WHERE chat=? AND owner=?",
                (max(0, held[0] - 1), max(0, held[1] - charged), self.chat, key),
            )
            db.execute(
                "INSERT INTO cm_charge VALUES(?,?,?,1,?)",
                (self.chat, receipt, self.owner, charged),
            )
            db.execute(
                "INSERT INTO cm_event(chat,owner,kind,at,payload) VALUES(?,?,?,?,?)",
                (
                    self.chat,
                    self.owner,
                    "model",
                    _now(),
                    dump(
                        dict(
                            role="pi.coding",
                            actual=actual,
                            accounted=charged,
                            basis="provider" if actual is not None else "unknown",
                            allocation=key,
                            receipt=receipt,
                            budget_mode="soft",
                        )
                    ),
                ),
            )

    def release_external(self, key):
        with self.mem.db(True) as db:
            db.execute(
                "DELETE FROM cm_reserve WHERE chat=? AND owner=?", (self.chat, key)
            )
            db.execute("DELETE FROM cm_inflight_detail WHERE ticket=?", (key,))

    def external(self, measured):
        # Compatibility for a caller delivering a single completed external receipt.
        key = uuid4().hex
        self.external_allocation(key, 1, max(1, measured or self.tokens))
        try:
            self.external_receipt(key, key, measured)
        finally:
            self.release_external(key)
        with self.mem.db() as db:
            c, t = self.totals(db)
        if c >= self.calls or t >= self.tokens:
            raise BudgetError("Pi 已达到共享会话配额（回执计量）")
