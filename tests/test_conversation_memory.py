"""Turn ownership, canonical state, historical readback and worker invariants."""

import json
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
from reproproof.chat_store import ChatStore
from reproproof.conversation_store import Memory
from reproproof.conversation import Conversation, StudyCancelled
from reproproof.conversation_protocol import settings
from reproproof.analyst.service import merge_document
from reproproof.conversation_evidence import read_result
from reproproof.research_runtime.store import Registry
from reproproof.web import WorkbenchServer


def uid():
    return uuid.uuid4().hex


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.chat = ChatStore(self.path / "chat.sqlite")
        self.mem = Memory(self.chat)
        self.cid = self.chat.create()["id"]

    def turn(self, q):
        return self.mem.begin(self.cid, uid(), q, {"q": q})[0]

    def edit(self, q, op, kind, target=None):
        t = self.turn(q)
        self.chat.set_message(t["assistant_id"], "已登记", status="completed")
        return self.mem.edit(
            self.cid,
            self.mem.state(self.cid)["version"],
            t["user_id"],
            q,
            [dict(op=op, kind=kind, quote=q, target=target)],
        )

    def test_corrections_retractions_and_old_snapshot(self):
        a = self.edit("仅使用CPU", "add", "constraint")["items"][0]
        self.edit("主指标采用MAE", "add", "decision")
        s = self.edit("现在允许一张RTX3090", "replace", "constraint", a["id"])
        self.assertEqual(
            {r["body"] for r in s["items"]}, {"现在允许一张RTX3090", "主指标采用MAE"}
        )
        self.assertEqual(self.mem.state(self.cid, 1)["items"], [a])
        t = self.turn("取消限制")
        with self.assertRaises(ValueError):
            self.mem.edit(
                self.cid,
                2,
                t["user_id"],
                "取消限制",
                [
                    dict(
                        op="retract",
                        kind="constraint",
                        quote="取消限制",
                        target=a["id"],
                    )
                ],
            )
        self.assertEqual(self.mem.state(self.cid)["version"], 3)
        self.edit("取消这项计算资源限制", "retract", "constraint", s["items"][-1]["id"])
        self.assertEqual(self.mem.state(self.cid)["items"][0]["body"], "主指标采用MAE")
        self.assertTrue(self.mem.recall(self.cid, "仅使用CPU")[0]["historical"])

    def test_migration_restart_full_raw_and_idempotency(self):
        other = self.chat.create()["id"]
        key = uid()
        old = self.chat.append(
            self.cid, "assistant", "开头" + "水文" * 7000 + "末尾：基准值742。"
        )
        first, new = self.mem.begin(self.cid, key, "查基准值", {})
        again, new2 = self.mem.begin(self.cid, key, "查基准值", {})
        self.assertEqual(first["user_id"], again["user_id"])
        self.assertFalse(new2)
        with self.assertRaises(ValueError):
            self.mem.begin(self.cid, key, "更改内容", {"q": "更改"})
        m = Memory(ChatStore(self.chat.path))
        self.assertEqual(
            len(m.store.get(self.cid)["messages"][0]["content"]), len(old["content"])
        )
        recalled = m.recall(self.cid, "基准值", mid=old["id"])[0]
        self.assertIn("742", recalled["text"])
        self.assertEqual(m.recall(other, "基准值", mid=old["id"]), [])
        pack = m.context(self.cid, first["user_id"], "查基准值")
        self.assertIn("742", pack["history"][0]["text"])
        self.assertLess(len(pack["history"][0]["text"]), 500)

    def test_summary_cursor_and_failed_cas(self):
        self.edit("主指标RMSE", "add", "decision")
        for i in range(10):
            self.chat.append(self.cid, "user", str(i) + " 请查源材料")
            self.chat.append(self.cid, "assistant", "已有讨论" + "测量" * 50)
        t = self.turn("继续讨论")

        class Broken:
            def call(self, *args):
                raise ValueError("invalid summary")

        self.mem.context(self.cid, t["user_id"], "继续讨论", Broken(), 50)
        self.assertEqual(self.mem.summary(self.cid)["cursor"], 0)

        class Good:
            def call(self, *args):
                return {"decisions": [], "open": [], "notes": "讨论过测量"}

        one = self.mem.context(self.cid, t["user_id"], "继续讨论", Good(), 50)
        two = self.mem.context(self.cid, t["user_id"], "继续讨论", Good(), 50)
        self.assertGreater(two["summary_cursor"], one["summary_cursor"])
        self.assertEqual(two["summary_version"], 2)

        class Raced:
            def call(_, *args):
                self.edit(
                    "主指标MAE",
                    "replace",
                    "decision",
                    self.mem.state(self.cid)["items"][0]["id"],
                )
                return {"decisions": [], "open": [], "notes": "旧快照"}

        self.chat.set_message(t["assistant_id"], "已答复", status="completed")
        for _ in range(8):
            self.chat.append(self.cid, "user", "另一个讨论")
        t = self.turn("新问题")
        self.mem.context(self.cid, t["user_id"], "新问题", Raced(), 50)
        self.assertEqual(self.mem.summary(self.cid)["version"], 2)

    def test_scoped_artifacts_and_text_manifestations(self):
        sid = uid()
        parent = self.path / "deep-research" / sid
        reg = Registry(parent / "registry", "analyst-" + sid)
        reg.init()
        for n in (1, 2):
            rev = f"rev-{n:012x}"
            d = parent / rev
            d.mkdir()
            steps = []
            for i in range(1, 10):
                f = d / f"{i}.json"
                f.write_text(json.dumps({"rows": [n * 10 + i]}))
                ref = reg.register(f, "observation")["record"]["ref"]
                steps.append(
                    {"folder": f"step-{i:02d}", "status": "observed", "ref": ref}
                )
            (d / "research_summary.json").write_text(
                json.dumps(
                    dict(session_id=sid, revision=rev, harness={"actions": steps})
                )
            )
        self.assertEqual(
            read_result(self.path, sid, "rev-000000000001", 1, "rows", 1)["value"], 11
        )
        self.assertEqual(
            read_result(self.path, sid, "rev-000000000002", 1, "rows", 1)["value"], 21
        )
        paper = {
            "id": "doc",
            "arxiv_id": "2501.00001v2",
            "access_level": "abstract",
            "text": "abstract",
        }
        pool = [paper.copy()]
        merge_document(pool, dict(paper, access_level="fulltext", text="verified body"))
        self.assertEqual(pool[0]["text"], "verified body")
        newer = [dict(paper, arxiv_id="2501.00001v3")]
        merge_document(newer, pool[0])
        self.assertEqual(newer[0]["access_level"], "abstract")

    def test_shared_quota_only_reserves_the_inflight_call(self):
        from reproproof.conversation_budget import Quota
        from reproproof.analyst.model import BudgetError

        with self.mem.db(True) as db:
            db.execute(
                "CREATE TABLE cm_reserve(chat,owner,cap,tokens,PRIMARY KEY(chat,owner))"
            )
        research = Quota(self.mem, self.cid, "research", 3, 5000)
        chat = Quota(self.mem, self.cid, "turn", 3, 5000)
        with research.ticket(2000) as a:
            a.update(sent=True, tokens=150)
            with chat.ticket(1200) as b:
                b.update(sent=True, tokens=75)
            with self.assertRaises(BudgetError):
                with chat.ticket(3200):
                    pass
        with self.mem.db() as db:
            self.assertEqual(research.totals(db), (2, 225))
        with self.assertRaises(BudgetError):
            research.external(77)

    def test_current_row_selection_is_bound_without_reusing_previous_request(self):
        from reproproof.conversation_protocol import table_slice

        self.assertEqual(
            table_slice("继续上一轮研究，这一版实际读取最初三行"),
            {"end": "first", "count": 3},
        )
        self.assertEqual(table_slice("读取末尾十二行"), {"end": "last", "count": 12})
        self.assertFalse(table_slice("分别比较前三行与最后两行"))

    def test_tool_receives_current_row_range_when_model_repeats_old_arguments(self):
        from reproproof.analyst.service import start_research
        from reproproof.analyst.model import Meter
        from reproproof.harness.catalog import Catalog

        data = self.path / "numbers.csv"
        data.write_text("year,value\n1,10\n2,15\n3,20\n4,25\n", encoding="utf8")
        key = Catalog(self.path).dataset(data)
        m = Meter("local", {})
        plans = iter(
            [
                {"action": "use", "id": "table.inspect"},
                {"action": "finish", "conclusion": "前两行"},
            ]
        )

        def reply(role, *args):
            if role == "next_action":
                return next(plans)
            if role == "bind_arguments":
                return {
                    "arguments": {
                        "end": "last",
                        "count": 3,
                        "columns": ["year", "value"],
                    }
                }
            return {"complete": True, "answer": "前两行"}

        m.call = reply
        r = start_research(
            dict(
                question="请实际读取最初两行",
                mode="harness",
                corpus_mode="provided",
                model_profile="local",
                harness={"dataset": key},
                conversation_state={
                    "items": [],
                    "state_version": 1,
                    "source_message": uid(),
                },
            ),
            self.path,
            meter=m,
        )
        self.assertEqual(r["status"], "completed")
        found = read_result(self.path, r["session_id"], r["revision"], 1, "selected")
        self.assertEqual([v["value"] for v in found["value"]], ["10", "15"])

    def test_protocol_state(self):
        with self.assertRaises(ValueError):
            settings(
                {
                    "items": [
                        dict(kind="constraint", body="前70%训练"),
                        dict(kind="constraint", body="前80%训练"),
                    ]
                }
            )
        self.assertEqual(
            settings(
                {
                    "items": [
                        dict(kind="constraint", body="前70%训练"),
                        dict(kind="decision", body="主指标改为RMSE"),
                    ]
                }
            ),
            (0.7, "RMSE"),
        )


class TurnTests(unittest.TestCase):
    def test_direct_active_turn_retry_and_versioned_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(__file__).resolve().parents[1]
            srv = WorkbenchServer(root, Path(tmp), 0, auth_required=False)
            try:
                c = srv.conversation
                chat = srv.chat_store.create()["id"]
                started = threading.Event()
                release = threading.Event()

                def turn(q, **kw):
                    return c.turn(
                        dict(
                            chat_id=chat,
                            request_id=uid(),
                            question=q,
                            provider="offline",
                            **kw,
                        )
                    )

                def trial(req, base, session_id, progress, meter):
                    self.assertEqual(
                        req["conversation_state"]["items"][0]["body"], "仅使用CPU"
                    )
                    started.set()
                    for _ in range(100):
                        meter.boundary()
                        if release.wait(0.02):
                            break
                    return dict(
                        revision="rev-000000000001",
                        status="completed",
                        findings={"answer": "测量完成"},
                        report=str(Path(base) / "research_report.md"),
                    )

                with patch(
                    "reproproof.analyst.service.start_research", side_effect=trial
                ):
                    first = turn("你好，请问你是谁？")
                    self.assertEqual(first["action"], "respond")
                    self.assertFalse(c.mem.tasks(chat))
                    turn(
                        "仅使用CPU",
                        edit=[dict(op="add", kind="constraint", quote="仅使用CPU")],
                    )
                    req = dict(
                        chat_id=chat,
                        request_id=uid(),
                        question="开始研究",
                        provider="local",
                        _explicit_study={
                            "mode": "harness",
                            "materials": [],
                            "corpus_mode": "provided",
                        },
                    )
                    job = c.turn(req)
                    self.assertTrue(started.wait(3))
                    job_id = job["job_id"]
                    c.mem.event(chat, job_id, "research.action", {"tool": "table.inspect", "artifact_ref": "rows@1"})
                    c.mem.event(chat, job_id, "research.action", {"tool": "table.inspect", "artifact_ref": "rows@1"})
                    c.mem.event(chat, job_id, "research.inputs_opened", {"materials": ["library:example"]})
                    status = turn("当前研究进度？", command="status", target=job_id)
                    self.assertIn("已打开 1 份", status["reply"])
                    self.assertEqual(status["observation_count"], 1)
                    self.assertIn("rows@1", status["reply"])
                    self.assertIn(req["question"], status["reply"])
                    self.assertEqual(c.turn(req)["job_id"], job["job_id"])
                    self.assertEqual(turn("什么是论文复现？")["action"], "respond")
                    self.assertEqual(
                        turn("暂停", command="pause", target=job["job_id"])[
                            "task_status"
                        ],
                        "pause_requested",
                    )
                    for _ in range(60):
                        if c.mem.tasks(chat)[0]["status"] == "paused":
                            break
                        time.sleep(0.025)
                    self.assertEqual(c.mem.tasks(chat)[0]["status"], "paused")
                    turn(
                        "以RMSE作为主指标",
                        edit=[
                            dict(op="add", kind="decision", quote="以RMSE作为主指标")
                        ],
                    )
                    turn("恢复", command="resume", target=job["job_id"])
                    release.set()
                    for _ in range(100):
                        if c.mem.tasks(chat)[0]["status"] == "completed":
                            break
                        time.sleep(0.025)
                    stopped = turn("取消当前研究", command="cancel", target=job_id)
                    self.assertEqual(stopped["current_status"], "completed")
                    self.assertFalse(stopped["control_applied"])
                    self.assertIn(stopped["revision"], stopped["reply"])
                    self.assertEqual(c.mem.recent_deliveries(chat)[0]["revision"], stopped["revision"])
                    other = srv.chat_store.create()["id"]
                    with patch.object(c, "limit_tokens", 0):
                        summary = c.turn(dict(chat_id=chat, request_id=uid(), provider="local",
                                              question="总结已实际得到的结果和待核对事项"))
                        self.assertEqual(summary["response_source"], "stored_research")
                        self.assertIn(stopped["revision"], summary["reply"])
                        mixed = c.turn(dict(chat_id=chat, request_id=uid(), provider="local",
                                            question="总结后请取消当前实验"))
                        self.assertNotIn("response_source", mixed)
                    self.assertEqual(c.mem.recent_deliveries(other), [])
                    self.assertIsNone(c.mem.run_progress(other, job_id))
                    self.assertEqual(c.mem.tasks(chat)[0]["state_version"], 1)
                    self.assertEqual(c.mem.state(chat)["version"], 2)
                    self.assertTrue(
                        any(
                            "须按新条件复核" in m["content"]
                            for m in srv.chat_store.get(chat)["messages"]
                        )
                    )
            finally:
                srv.server_close()
