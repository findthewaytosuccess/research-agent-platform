"""Cited bibliography delivery, including archived chats served from the owning revision."""

import json
from pathlib import Path
import tempfile
import unittest
import uuid

from fastapi.testclient import TestClient
from reproproof.web import create_app
from reproproof.analyst.literature_view import chat_answer, collection_answer, source_link


class LiteratureViewTests(unittest.TestCase):
    def setUp(self):
        self.papers = {
            "b": {
                "title": "Method B",
                "year": 2025,
                "access_level": "abstract",
                "doi": "10.1000/example",
                "facts": {"problem": {"value": "A different protocol.", "evidence_id": "bbbbbbbb-0123"}},
            },
            "a": {
                "title": "Method A",
                "year": 2024,
                "access_level": "fulltext",
                "arxiv_id": "2201.00001v2",
                "facts": {"mechanism": {"value": "Shared rewards.", "evidence_id": "aaaaaaaa-0123"}},
            },
        }
        self.raw = "已收集两篇：(1) Method A——共享奖励（aaaaaaaa）；(2) Method B——不同协议（bbbbbbbb）。还缺配对实验。"
        self.request = {"question": "帮我搜集相关研究。"}

    def test_inline_list_pins_titles_to_actual_sources_and_preserves_scope(self):
        answer = collection_answer(self.raw, self.papers)
        self.assertIn(
            "### 1. [Method A](https://arxiv.org/abs/2201.00001v2) · 2024 · 全文\n\n共享奖励", answer
        )
        self.assertIn(
            "### 2. [Method B](https://doi.org/10.1000/example) · 2025 · 摘要\n\n不同协议", answer
        )
        self.assertNotIn("aaaaaaaa", answer)
        self.assertIn("还缺配对实验。", answer)

    def test_ambiguous_citations_keep_the_original_claims_and_missing_link_is_explicit(self):
        self.papers["b"].pop("doi")
        self.papers["b"]["url"] = "javascript:invalid"
        self.papers["b"]["facts"]["problem"]["evidence_id"] = "aaaaaaaa-9999"
        text = collection_answer(self.raw, self.papers)
        self.assertIn(self.raw, text)
        self.assertIn("未登记公开链接", text)
        self.assertNotIn("javascript:", text)
        self.assertIsNone(source_link({"title": "Unpublished local notes", "ref": "D:/private/doc.txt"}))
        self.assertIn(
            "Method A",
            chat_answer(
                {"papers": self.papers, "request": self.request, "findings": {"answer": "部分证据。"}}
            ),
        )
        experiment = dict(
            papers=self.papers, request=self.request, findings={"answer": "Δ=0.03"}, pilot={"id": "pilot"}
        )
        self.assertEqual(chat_answer(experiment), "Δ=0.03")

    def test_completed_research_persists_the_readable_bibliography(self):
        import time
        from unittest.mock import patch
        from reproproof.web import WorkbenchServer

        with (
            tempfile.TemporaryDirectory() as tmp,
            WorkbenchServer(Path(__file__).resolve().parents[1], tmp, 0) as app,
        ):
            cid = app.chat_store.create()["id"]
            study = dict(
                request=self.request,
                findings={"answer": self.raw},
                papers=self.papers,
                revision="rev-0123456789ab",
                status="completed",
                report=str(Path(tmp) / "report.md"),
            )
            with patch("reproproof.analyst.service.start_research", return_value=study):
                receipt = app.conversation.turn(
                    dict(
                        chat_id=cid,
                        request_id=uuid.uuid4().hex,
                        question=self.request["question"],
                        provider="local",
                        _explicit_study=dict(mode="harness", materials=[], corpus_mode="provided"),
                    )
                )
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    message = app.chat_store.get(cid)["messages"][-1]
                    if message.get("result"):
                        break
                    time.sleep(0.02)
            self.assertEqual(message.get("job_id"), receipt["job_id"])
            self.assertEqual(message["result"]["literature_view"], 1)
            self.assertEqual(message["content"], collection_answer(self.raw, self.papers))

    def test_binding_a_finished_study_preserves_links_in_its_first_chat_message(self):
        from reproproof.conversation_binding import bind

        with tempfile.TemporaryDirectory() as tmp, TestClient(
            create_app(out=tmp, auth_required=False), base_url="http://localhost:8765"
        ) as client:
            app = client.app.state.workbench
            sid, rev = uuid.uuid4().hex, "rev-0123456789ab"
            folder = Path(tmp) / "deep-research" / sid / rev
            folder.mkdir(parents=True)
            request = {**self.request, "model_profile": "deepseek"}
            findings = {"answer": self.raw}
            state = dict(request=request, revision=rev, findings=findings, papers=self.papers, status="completed")
            for name, value in (("research_summary", state), ("papers", self.papers),
                                ("request", request), ("findings", findings)):
                (folder / (name + ".json")).write_text(json.dumps(value), encoding="utf8")
            (folder.parent / "latest.json").write_text(json.dumps({"revision":rev}), encoding="utf8")
            chat, job = bind(app.conversation, sid, None)
            url = "/api/chats/" + chat
            expected = collection_answer(self.raw, self.papers)
            reply = client.get(url).json()["messages"][0]
            self.assertEqual(reply["content"], expected)
            self.assertEqual(reply["job_id"], job)

            # Older bindings attached the revision without a job ID or a preceding user turn.
            legacy_metadata = {"result": {"session_id": sid, "revision": rev, "provider": "deepseek"}}
            with app.conversation.mem.db(True) as db:
                db.execute("UPDATE messages SET content=?, metadata_json=? WHERE chat_id=? AND id=?",
                           (self.raw, json.dumps(legacy_metadata), chat, reply["id"]))
            self.assertEqual(client.get(url).json()["messages"][0]["content"], expected)
            self.assertEqual(app.chat_store.get(chat)["messages"][0]["content"], self.raw)

    def test_existing_http_chat_uses_owned_pinned_revision_without_modifying_messages(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            TestClient(create_app(out=tmp, auth_required=False), base_url="http://localhost:8765") as client,
        ):
            service = client.app.state.workbench
            chat = service.chat_store.create()["id"]
            sid, jid = uuid.uuid4().hex, uuid.uuid4().hex
            rev = "rev-0123456789ab"
            folder = Path(tmp) / "deep-research" / sid / rev
            folder.mkdir(parents=True)
            for name, value in (
                ("request", self.request),
                ("papers", self.papers),
                ("findings", {"answer": self.raw}),
            ):
                (folder / (name + ".json")).write_text(json.dumps(value), encoding="utf8")
            service.chat_store.append(chat, "user", self.request["question"])
            m = service.chat_store.append(
                chat,
                "assistant",
                self.raw,
                status="completed",
                job_id=jid,
                result={"session_id": sid, "revision": rev, "state_version": 1},
            )
            url = "/api/chats/" + chat
            self.assertEqual(client.get(url).json()["messages"][-1]["content"], self.raw)
            with service.conversation.mem.db(True) as db:
                db.execute(
                    "INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (jid, chat, sid, 1, "completed", "完成", rev, None, m["id"], "{}", 1),
                )
            actual = client.get(url).json()["messages"][-1]["content"]
            self.assertEqual(actual, collection_answer(self.raw, self.papers))
            self.assertEqual(service.chat_store.get(chat)["messages"][-1]["content"], self.raw)
