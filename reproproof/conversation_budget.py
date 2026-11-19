"""Atomic shared quota. Ordinary calls reserve only while in flight; Pi reports after response."""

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

    def available_tokens(self):
        with self.mem.db() as db:
            _, held_and_spent = self.totals(db)
        return max(0, self.tokens - held_and_spent)

    @contextmanager
    def ticket(self, upper, input_bound=None):
        from .analyst.model import subtask_owner
        subtask = subtask_owner.get()
        owner = f"{self.owner}/{subtask}" if subtask else self.owner
        key = uuid4().hex
        with self.mem.db(True) as db:
            from .conversation_recovery import alive

            db.execute(
                "CREATE TABLE IF NOT EXISTS cm_inflight_detail(ticket TEXT PRIMARY KEY,pid INTEGER,run TEXT,input_bound INTEGER)"
            )
            stale = list(
                db.execute(
                    "SELECT r.owner,d.pid,d.run,d.input_bound FROM cm_reserve r JOIN cm_inflight_detail d ON r.owner=d.ticket WHERE r.chat=?",
                    (self.chat,),
                )
            )
            for ticket, pid, run, bound in stale:
                if not alive(pid):
                    db.execute(
                        "INSERT OR IGNORE INTO cm_charge VALUES(?,?,?,1,?)",
                        (self.chat, ticket, run, bound),
                    )
                    db.execute(
                        "DELETE FROM cm_reserve WHERE chat=? AND owner=?",
                        (self.chat, ticket),
                    )
                    db.execute(
                        "DELETE FROM cm_inflight_detail WHERE ticket=?", (ticket,)
                    )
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

    def external(self, measured):
        from .chat_store import _now
        from .conversation_store import dump

        with self.mem.db(True) as db:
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
                            actual=measured,
                            accounted=measured or 0,
                            basis="provider" if measured is not None else "unknown",
                        )
                    ),
                ),
            )
            db.execute(
                "INSERT INTO cm_charge VALUES(?,?,?,1,?)",
                (self.chat, uuid4().hex, self.owner, measured or 0),
            )
            c, t = self.totals(db)
        if c >= self.calls or t >= self.tokens:
            raise BudgetError("Pi 已达到共享会话配额（回执计量）")
