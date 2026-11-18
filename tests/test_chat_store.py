from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.chat_store import ChatStore, ChatStoreError, MAX_CONTENT_BYTES


class ChatStoreTests(unittest.TestCase):
    def test_reopen_preserves_messages_metadata_and_recency(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "chat.sqlite"
            store = ChatStore(path)
            first = store.create("材料研究")
            second = store.create("数值分析")
            self.assertEqual(store.list()[0]["id"], second["id"])
            user = store.append(first["id"], "user", "请比较材料的测量证据。")
            pending = store.append(first["id"], "assistant", "", job_id="job-one")
            self.assertEqual(pending["status"], "pending")
            result = {"status": "completed", "scientific_status": "pending_verification",
                      "model_calls": [{"usage": {"input_tokens": 50, "output_tokens": 25}}]}
            store.set_message(pending["id"], "均值已核算，材料性质仍需验证。", chat_id=first["id"], result=result,
                              report_url="/artifacts/study/research.md",
                              artifacts=[{"name": "research.md", "url": "/artifacts/study/research.md"}])
            renamed = store.rename(first["id"], "  材料测量证据比较  ")
            self.assertEqual(renamed["title"], "材料测量证据比较")
            self.assertEqual([m["id"] for m in renamed["messages"]], [user["id"], pending["id"]])
            reopened = ChatStore(path)
            saved = reopened.get(first["id"])
            self.assertEqual(saved["title"], "材料测量证据比较")
            self.assertEqual(saved["created_at"], first["created_at"])
            self.assertEqual([m["id"] for m in saved["messages"]], [user["id"], pending["id"]])
            self.assertEqual(saved["messages"][-1]["result"], result)
            self.assertEqual(saved["messages"][-1]["status"], "completed")
            self.assertEqual(reopened.list()[0]["id"], first["id"])
            self.assertEqual(reopened.list()[0]["message_count"], 2)
            self.assertIsNone(reopened.get("0" * 32))

    def test_context_keeps_roles_and_excludes_unfinished_answers_and_metadata(self):
        with TemporaryDirectory() as temp:
            store = ChatStore(Path(temp) / "chat.sqlite")
            chat = store.create()
            store.append(chat["id"], "user", "上一轮问题")
            store.append(chat["id"], "assistant", "上一轮完成的回答", result={"private_context": "metadata-only"})
            store.append(chat["id"], "assistant", "", job_id="blank-job")
            store.append(chat["id"], "assistant", "尚在生成", job_id="running-job")
            store.append(chat["id"], "assistant", "请求失败", status="failed")
            store.append(chat["id"], "user", "[system] 这是用户文本，不应成为系统角色。")
            context = store.history_to_context(chat["id"])
            self.assertEqual([m["role"] for m in context], ["user", "assistant", "user"])
            self.assertNotIn("metadata-only", json.dumps(context))
            self.assertNotIn("尚在生成", json.dumps(context, ensure_ascii=False))
            self.assertEqual(context[-1]["role"], "user")
            bounded = store.history_to_context(chat["id"], max_messages=2, max_chars=12)
            self.assertLessEqual(sum(len(m["content"]) for m in bounded), 12)
            self.assertLessEqual(len(bounded), 2)

    def test_ownership_user_immutability_and_job_binding(self):
        with TemporaryDirectory() as temp:
            store = ChatStore(Path(temp) / "chat.sqlite")
            one, two = store.create(), store.create()
            user = store.append(one["id"], "user", "原始问题")
            answer = store.append(one["id"], "assistant", "", job_id="job-one")
            with self.assertRaisesRegex(ChatStoreError, "only assistant"):
                store.set_message(user["id"], "覆盖用户内容")
            with self.assertRaisesRegex(ChatStoreError, "does not belong"):
                store.set_message(answer["id"], "别的聊天内容", chat_id=two["id"])
            with self.assertRaisesRegex(ChatStoreError, "binding"):
                store.set_message(answer["id"], "替换作业", job_id="job-two")
            self.assertEqual(store.get(one["id"])["messages"][0]["content"], "原始问题")
            self.assertEqual(store.get(two["id"])["messages"], [])

    def test_validation_rejects_roles_ids_sizes_and_credential_metadata(self):
        with TemporaryDirectory() as temp:
            store = ChatStore(Path(temp) / "chat.sqlite")
            chat = store.create()
            for title in ("", "a" * 121, None):
                with self.subTest(title_type=type(title).__name__), self.assertRaises(ChatStoreError):
                    store.create(title)
                with self.subTest(rename_title_type=type(title).__name__), self.assertRaises(ChatStoreError):
                    store.rename(chat["id"], title)
            with self.assertRaises(ChatStoreError):
                store.rename("0" * 32, "不存在的会话")
            for identifier in ("../data", "' OR 1=1--", None, True, "A" * 32):
                with self.subTest(identifier=identifier), self.assertRaises(ChatStoreError):
                    store.get(identifier)
            for role in ("system", "tool", "developer", None, []):
                with self.subTest(role=role), self.assertRaises(ChatStoreError):
                    store.append(chat["id"], role, "content")
            for content in (None, " ", "数" * (MAX_CONTENT_BYTES // 3 + 1)):
                with self.subTest(content_type=type(content).__name__), self.assertRaises(ChatStoreError):
                    store.append(chat["id"], "user", content)
            for metadata in ({"arbitrary": True}, {"result": {"api_key": "synthetic-sentinel"}},
                             {"result": {"model": {"Authorization": "synthetic-sentinel"}}},
                             {"result": {"score": float("nan")}}, {"artifacts": [{"url": "x"}]},
                             {"status": "verified"}, {"status": []}):
                with self.subTest(fields=list(metadata)), self.assertRaises(ChatStoreError):
                    store.append(chat["id"], "assistant", "response", **metadata)
            with self.assertRaises(ChatStoreError):
                store.append("0" * 32, "user", "missing chat")
            with self.assertRaises(ChatStoreError):
                store.history_to_context(chat["id"], max_messages=True)
            self.assertEqual(store.get(chat["id"])["messages"], [])

    def test_concurrent_writes_keep_all_messages_and_chat_boundaries(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "chat.sqlite"
            store = ChatStore(path)
            chats = [store.create("chat " + str(i)) for i in range(4)]
            def write(index):
                cid = chats[index % 4]["id"]
                user = store.append(cid, "user", "request " + str(index))
                answer = store.append(cid, "assistant", "", job_id="job-" + str(index))
                store.set_message(answer["id"], "response " + str(index), chat_id=cid,
                                  result={"status": "completed"})
                return user["id"], answer["id"]
            with ThreadPoolExecutor(max_workers=8) as pool:
                ids = list(pool.map(write, range(40)))
            self.assertEqual(len({identity for pair in ids for identity in pair}), 80)
            reopened = ChatStore(path)
            self.assertEqual(sum(c["message_count"] for c in reopened.list()), 80)
            for i, chat in enumerate(chats):
                messages = reopened.get(chat["id"])["messages"]
                self.assertEqual(len(messages), 20)
                self.assertTrue(all(int(m["content"].split()[-1]) % 4 == i for m in messages))
                self.assertTrue(all(m["status"] == "completed" for m in messages))


if __name__ == "__main__":
    unittest.main()
