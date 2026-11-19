"""Atomic shared quota. Ordinary calls reserve only while in flight; Pi reports after response."""

from contextlib import contextmanager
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

    @contextmanager
    def ticket(self, upper):
        key = uuid4().hex
        with self.mem.db(True) as db:
            c, t = self.totals(db)
            if c >= self.calls or t + upper > self.tokens:
                raise BudgetError("本会话剩余模型预算不足")
            db.execute(
                "INSERT INTO cm_reserve VALUES(?,?,1,?)", (self.chat, key, upper)
            )
        actual = {"tokens": upper, "sent": False}
        try:
            yield actual
        finally:
            with self.mem.db(True) as db:
                db.execute(
                    "DELETE FROM cm_reserve WHERE chat=? AND owner=?", (self.chat, key)
                )
                if actual["sent"]:
                    db.execute(
                        "INSERT INTO cm_charge VALUES(?,?,?,1,?)",
                        (self.chat, key, self.owner, actual["tokens"]),
                    )

    def external(self, measured):
        with self.mem.db(True) as db:
            db.execute(
                "INSERT INTO cm_charge VALUES(?,?,?,1,?)",
                (self.chat, uuid4().hex, self.owner, measured or 0),
            )
            c, t = self.totals(db)
        if c >= self.calls or t >= self.tokens:
            raise BudgetError("Pi 已达到共享会话配额（回执计量）")
