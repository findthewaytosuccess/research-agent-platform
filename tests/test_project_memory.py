"""Project instructions, read-through notes and scoped recall at real chat entry points."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient
from reproproof.api import create_app
from reproproof.conversation_protocol import compile_conditions, resolved_settings
from reproproof.context_assembler import ContextAssembler
from reproproof.project_memory import dependencies
from reproproof.conversation_store import dump


class ProjectMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.client = TestClient(
            create_app(out=self.path, auth_required=False),
            base_url="http://localhost:8765",
            headers={"Origin": "http://localhost:8765"},
        )
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.server = self.client.app.state.workbench
        self.mem = self.server.conversation.mem
        self.project = self.post("library/folders", {"name": "水文"})["id"]
        self.other_project = self.post("library/folders", {"name": "材料"})["id"]
        self.a = self.new_chat(self.project)
        self.b = self.new_chat(self.project)
        self.other = self.new_chat(self.other_project)

    def post(self, path, payload):
        r = self.client.post("/api/" + path, json=payload)
        self.assertLess(r.status_code, 300, r.text)
        return r.json()

    def new_chat(self, project):
        return self.post("chats", dict(project_id=project))["id"]

    def turn(self, chat, question, **opts):
        return self.post(
            "turns",
            dict(
                chat_id=chat,
                request_id=uuid.uuid4().hex,
                question=question,
                mode="agent",
                provider=opts.pop("provider", "offline"),
                sources=[],
                cases=[],
                max_actions=1,
                max_experiments=0,
                **opts,
            ),
        )

    def panel(self, chat, **query):
        res = self.client.get(f"/api/conversations/{chat}/project-memory", params=query)
        self.assertLess(res.status_code, 300, res.text)
        return res.json()

    def remember(self, chat, text):
        return self.turn(chat, text, edit=[dict(kind="decision", op="add", quote=text)])

    def context(self, chat, question):
        t = self.mem.begin(chat, uuid.uuid4().hex, question, {"question": question})[0]
        return self.mem.context(chat, t["user_id"], question)

    def test_project_defaults_override_freeze_and_explicit_revision(self):
        self.turn(self.a, "项目约定：主指标=RMSE")
        self.turn(self.a, "/memory set 训练比例 = 前七成用于训练")
        first = self.mem.state(self.b)
        self.assertEqual(resolved_settings(compile_conditions(first)), (0.7, "RMSE"))
        stamp = self.panel(self.b)
        self.turn(self.a, "本项目的主指标改为MAE")
        stale = self.turn(
            self.b,
            "/memory unset 主指标",
            memory_at={k: stamp[k] for k in ("project", "revision", "private")},
        )
        self.assertEqual(stale["action"], "error")
        second = self.mem.state(self.b)
        self.assertGreater(second["version"], first["version"])
        self.assertEqual(resolved_settings(compile_conditions(second)), (0.7, "MAE"))
        self.assertEqual(self.mem.state(self.b, first["version"]), first)
        self.assertIn("MAE", self.turn(self.b, "当前有效约束有哪些")["reply"])
        self.turn(self.b, "主指标改为RMSE")
        self.assertEqual(
            resolved_settings(compile_conditions(self.mem.state(self.b))), (0.7, "RMSE")
        )
        self.assertEqual(
            resolved_settings(compile_conditions(self.mem.state(self.a))), (0.7, "MAE")
        )
        self.assertEqual(self.mem.state(self.other)["items"], [])
        self.post("chats/" + self.b + "/move", dict(project_id=self.other_project))
        self.assertEqual(
            resolved_settings(compile_conditions(self.mem.state(self.b))), (0.8, "RMSE")
        )
        self.assertEqual(self.mem.state(self.b, first["version"]), first)
        self.assertEqual(
            self.turn(self.a, "/memory unset 训练比例")["action"], "respond"
        )
        self.assertEqual(
            resolved_settings(compile_conditions(self.mem.state(self.a))), (0.8, "MAE")
        )

    def test_index_detail_and_forgetting_after_correction(self):
        old = "采用 AquiferCode 进行井位校准，颜色为蓝。"
        mid = self.remember(self.a, old)["user_id"]
        note = self.panel(self.b, q="AquiferCode")["index"][0]
        self.assertEqual((note["source"], note["chat"]), (mid, self.a))
        ctx = self.context(self.b, "AquiferCode 如何校准")
        self.assertEqual(
            [v["id"] for v in ctx["project_memory"]["recalled"]], [note["id"]]
        )
        self.assertNotIn(old, [v["body"] for v in ctx["active"]["items"]])
        self.assertFalse(
            self.context(self.b, "satellite")["project_memory"]["recalled"]
        )
        self.assertIn(old, self.turn(self.b, "/memory read " + note["id"])["reply"])
        aid = self.server.chat_store.append(
            self.b,
            "assistant",
            "早期解释为蓝色",
            result=dict(
                state_version=0,
                project_memory_reads=dependencies(ctx["project_memory"]),
            ),
        )["id"]
        job = uuid.uuid4().hex
        with self.mem.db(True) as db:
            db.execute(
                "INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job,
                    self.b,
                    uuid.uuid4().hex,
                    0,
                    "completed",
                    "done",
                    "rev-0123456789ab",
                    None,
                    aid,
                    dump({"question": "早期解释"}),
                    1,
                ),
            )
            from reproproof.project_memory import context_dependencies

            pack = {
                "history": [{"id": aid}],
                "project_memory": {
                    **ctx["project_memory"],
                    "index": [],
                    "recalled": [],
                },
            }
            self.assertEqual(
                context_dependencies(db, self.b, pack)["ids"], [note["id"]]
            )
        self.assertEqual(
            self.mem.recent_deliveries(self.b, version=0, for_context=True)[0][
                "message"
            ],
            aid,
        )
        current = self.context(self.b, "蓝色")
        self.assertIn(aid, [v["id"] for v in current["history"]])
        new = "井位校准采用 AquiferCode，颜色改为红。"
        self.turn(
            self.a,
            new,
            edit=[dict(kind="decision", op="replace", target=note["id"], quote=new)],
        )
        after = self.context(self.b, "AquiferCode 校准")
        self.assertNotIn("早期解释为蓝色", dump(after))
        self.assertFalse(
            self.mem.recent_deliveries(self.b, version=0, for_context=True)
        )
        self.assertEqual(
            self.mem.recent_deliveries(self.b, version=0)[0]["message"], aid
        )
        self.assertNotIn(old, dump(after))
        self.assertIn(new, dump(after["project_memory"]["recalled"]))
        self.assertIn(
            old,
            self.client.get(
                f"/api/conversations/{self.a}/recall", params={"mid": mid}
            ).json()["matches"][0]["text"],
        )
        fresh = self.panel(self.b, q="AquiferCode")["index"][0]
        self.assertGreaterEqual(
            self.client.get(
                f"/api/conversations/{self.b}/project-memory",
                params={"ref": note["id"]},
            ).status_code,
            400,
        )
        self.turn(self.b, "/memory forget " + fresh["id"])
        self.assertFalse(self.panel(self.b)["index"])
        self.assertIn(new, [r["body"] for r in self.mem.state(self.a)["items"]])

    def test_index_scope_auto_toggle_privacy_and_trash(self):
        self.remember(self.a, "Calibration threshold is provisional.")
        self.assertEqual(len(self.panel(self.b)["index"]), 1)
        self.assertFalse(self.panel(self.other)["index"])
        self.turn(self.b, "/memory auto off")
        self.assertFalse(
            self.context(self.b, "Calibration")["project_memory"]["recalled"]
        )
        self.turn(self.b, "/memory auto on")
        self.post("chats/" + self.a + "/trash", {})
        self.assertFalse(self.panel(self.b)["index"])
        self.post("chats/" + self.a + "/restore", {})
        self.assertEqual(len(self.panel(self.b)["index"]), 1)
        self.turn(self.a, "项目约定：报告语言=中文")
        self.server.mark_private_chat(self.a)
        self.assertFalse(self.panel(self.b)["rules"])
        self.turn(self.b, "项目约定：报告语言=英文")
        self.assertEqual(self.panel(self.b)["rules"]["报告语言"]["text"], "英文")
        self.turn(self.a, "项目约定：报告语言=保密测站记号")
        self.assertFalse(self.panel(self.b)["index"])
        self.assertNotIn("保密测站", dump(self.context(self.b, "测站")))
        self.server.mark_private_chat(self.b)
        private = self.panel(self.b)
        self.assertIn("保密测站", dump(private["rules"]))
        self.assertTrue(private["private"])
        self.assertTrue(private["index"])
        self.post("chats/" + self.a + "/move", dict(project_id=self.other_project))
        self.assertFalse(self.panel(self.b)["index"])
        self.assertFalse(self.panel(self.b)["rules"]["报告语言"]["source_visible"])
        alone = self.new_chat(None)
        self.assertIsNone(self.panel(alone))
        self.assertIn("放入研究项目", self.turn(alone, "/memory")["reply"])

    def test_lookup_finds_an_exact_fact_beyond_the_index_preview(self):
        fact = "长期指标 CalibrationZeta-62 以每小时为单位。"
        text = "重复背景。" * 600 + fact
        receipt = self.turn(
            self.a, text, edit=[dict(kind="decision", op="add", quote=fact)]
        )
        self.assertEqual(receipt["action"], "respond")
        msg = self.server.chat_store.append(self.a, "assistant", "已记录实验")["id"]
        sid, job, rev = uuid.uuid4().hex, uuid.uuid4().hex, "rev-0123456789ab"
        with self.mem.db(True) as db:
            db.execute(
                "INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job,
                    self.a,
                    sid,
                    1,
                    "completed",
                    "done",
                    rev,
                    None,
                    msg,
                    dump({"question": text}),
                    1,
                ),
            )
            db.execute(
                "INSERT INTO cm_observation VALUES(?,?,?,?,?,?,?)",
                (self.a, job, sid, rev, 1, "obs@v1", 1),
            )
        ctx = self.context(self.b, "CalibrationZeta")
        research, decision = (
            next(x for x in ctx["project_memory"]["recalled"] if x["type"] == kind)
            for kind in ("research", "decision")
        )
        self.assertEqual(
            (decision["source"], decision["text"]), (receipt["user_id"], fact)
        )
        result = research
        self.assertGreater(result["offset"], 2000)
        self.assertIn("CalibrationZeta-62", result["text"])
        self.assertLessEqual(len(result["text"]), 500)
        self.assertEqual(self.panel(self.b, ref=result["id"])["detail"]["text"], text)

    def test_compaction_evicts_optional_project_details_but_keeps_current_rules(self):
        self.turn(self.a, "/memory set 主指标 = MAE")
        for i in range(3):
            self.remember(self.a, "AquiferCode " + str(i) + "校准" * 280)
        ctx = self.context(self.b, "AquiferCode")
        self.assertTrue(ctx["project_memory"]["recalled"])
        messages, record = ContextAssembler().assemble(
            "choose", ctx, 2200, 200, compact=True
        )
        self.assertIn("主指标：MAE", messages[1]["content"])
        self.assertTrue(
            any(r["section"].startswith("project_memory.") for r in record["omitted"])
        )
        self.assertTrue(ctx["project_memory"]["recalled"])
        self.assertEqual(len(self.panel(self.b)["index"]), 3)

    def test_model_reads_scoped_note_and_rechecks_if_withdrawn_during_generation(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        # The former lock striping mapped these two valid chats to the same mutex.
        with patch(
            "reproproof.chat_store.uuid.uuid4",
            side_effect=[uuid.UUID(int=41), uuid.UUID(int=42)],
        ):
            self.a, self.b = [
                self.server.chat_store.create(project_id=self.project)["id"]
                for _ in range(2)
            ]
        fact = "测站代号 Cedar-47。"
        mid = self.remember(self.a, fact)["user_id"]
        ref = self.panel(self.b, q="Cedar")["index"][0]["id"]

        def select(meter, instruction, pack, source):
            self.assertEqual(pack["project_memory"]["recalled"][0]["id"], ref)
            return {"action": "read", "read": {"project_memory_id": ref}}

        with patch(
            "reproproof.conversation.decide_with_context",
            return_value={"action": "read", "read": {"revision": "current"}},
        ):
            original = self.turn(
                self.b, "请从项目记忆中查 Cedar 的原话和来源", provider="deepseek"
            )
            self.assertEqual(original["evidence"]["source_message"], mid)
            self.assertIn(f"/?chat={self.a}#message-{mid}", original["reply"])
        with patch("reproproof.conversation.decide_with_context", side_effect=select):
            got = self.turn(self.b, "请回查 Cedar 的测站代号", provider="deepseek")
        self.assertIn(fact, got["reply"])
        self.assertEqual(
            (got["evidence"]["source_message"], got["evidence"]["project_memory_id"]),
            (mid, ref),
        )
        with patch(
            "reproproof.conversation.decide_with_context",
            return_value={"action": "read", "read": {"project_memory_id": ref}},
        ):
            blocked = self.turn(self.other, "查一下测站代号", provider="deepseek")
        self.assertEqual(blocked["action"], "clarify")
        self.assertNotIn(fact, blocked["reply"])

        started, release = Event(), Event()

        def pending(*args):
            started.set()
            release.wait(8)
            return {"action": "respond", "reply": fact}

        with (
            patch("reproproof.conversation.decide_with_context", side_effect=pending),
            ThreadPoolExecutor(1) as pool,
        ):
            response = pool.submit(
                self.turn, self.b, "Cedar 的代号是什么", provider="deepseek"
            )
            try:
                self.assertTrue(started.wait(5))
                self.turn(self.a, "/memory forget " + ref)
            finally:
                release.set()
            stale = response.result(timeout=5)
        self.assertTrue(stale["memory_changed"])
        self.assertEqual(stale["action"], "clarify")
        self.assertNotIn("Cedar", stale["reply"])
        self.assertNotIn(fact, dump(self.context(self.b, "Cedar")))

    def test_project_instruction_compound_query_and_inherited_field_names(self):
        changed = self.turn(self.a, "本项目的主指标改为RMSE，然后列出当前有效约束")
        self.assertIn("已保存项目约定", changed["reply"])
        self.assertEqual(changed["query_results"][0]["query"], "project_memory")
        self.turn(self.a, "/memory set 训练比例 = 前七成用于训练")
        state = self.mem.state(self.b)
        fields = compile_conditions(state, "按本项目已登记的训练比例与主指标报告")
        self.assertEqual(resolved_settings(fields), (0.7, "RMSE"))
        bad = compile_conditions(state, "沿用项目约定，主指标使用 AUC")
        self.assertEqual(bad["fields"]["primary_metric"]["parse_status"], "unsupported")

    def test_research_receipts_require_an_observation_and_pin_its_revision(self):
        sid, job = uuid.uuid4().hex, uuid.uuid4().hex
        rev = "rev-0123456789ab"
        msg = self.server.chat_store.append(self.a, "assistant", "数值已校验")["id"]
        with self.mem.db(True) as db:
            db.execute(
                "INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job,
                    self.a,
                    sid,
                    4,
                    "completed",
                    "done",
                    rev,
                    None,
                    msg,
                    dump({"question": "水位基线校准"}),
                    1,
                ),
            )
        self.assertFalse(self.panel(self.b, q="校准")["index"])
        with self.mem.db(True) as db:
            db.execute(
                "INSERT INTO cm_observation VALUES(?,?,?,?,?,?,?)",
                (self.a, job, sid, rev, 4, "artifact@v1", 1),
            )
        entry = self.panel(self.b, ref=job)["detail"]
        self.assertEqual(
            (entry["sid"], entry["revision"], entry["state_version"]), (sid, rev, 4)
        )
        self.assertEqual(entry["observations"], [dict(step=1, ref="artifact@v1")])
        self.assertIn("artifact@v1", self.turn(self.b, "/memory read " + job)["reply"])
        self.assertFalse(self.panel(self.other, q="校准")["index"])


@unittest.skipUnless(
    os.environ.get("CHAT_TEST_DB_URL"), "Dedicated MySQL chat fixture required"
)
class MySQLProjectMemoryTests(unittest.TestCase):
    def test_project_memory_persists_and_same_project_id_is_isolated_across_users(self):
        from reproproof.auth.config import Settings
        from reproproof.conversation_store import Memory
        from reproproof.mysql_chat_store import MySQLChatStore
        from reproproof.project_memory import command, view

        with patch.dict(
            os.environ,
            {
                "AUTH_DB_URL": os.environ["CHAT_TEST_DB_URL"],
                "AUTH_DB_USERNAME": os.environ.get("CHAT_TEST_DB_USERNAME", "root"),
                "AUTH_DB_PASSWORD": os.environ.get("CHAT_TEST_DB_PASSWORD", ""),
            },
        ):
            settings = Settings.from_env()
        self.assertTrue(settings.database.startswith("reproproof_chat_test_"))
        group, principal = uuid.uuid4().hex, uuid.uuid4().hex
        store = MySQLChatStore(settings, principal_id=principal)
        memory = Memory(store)
        a, b = [store.create(project_id=group)["id"] for _ in range(2)]
        q = "/memory set 主指标 = RMSE"
        row = memory.begin(a, uuid.uuid4().hex, q, {"q": q})[0]
        command(memory, a, row["user_id"], q, ("set", "主指标 = RMSE"))
        q = "测站代号 Cedar-47"
        row = memory.begin(a, uuid.uuid4().hex, q, {"q": q})[0]
        memory.edit(
            a,
            memory.state(a)["version"],
            row["user_id"],
            q,
            [dict(op="add", kind="decision", quote=q)],
        )
        reopened = Memory(MySQLChatStore(settings, principal_id=principal))
        self.assertEqual(
            resolved_settings(compile_conditions(reopened.state(b)))[1], "RMSE"
        )
        with reopened.db() as db:
            entry = view(db, b, query="Cedar")["index"][0]
            self.assertEqual(
                view(db, b, read=entry["id"])["detail"]["source"], row["user_id"]
            )
        other_store = MySQLChatStore(settings, principal_id=uuid.uuid4().hex)
        other = other_store.create(project_id=group)["id"]
        with Memory(other_store).db() as db:
            self.assertFalse(view(db, other)["rules"])
            self.assertFalse(view(db, other)["index"])
            with self.assertRaises(ValueError):
                view(db, other, read=entry["id"])
