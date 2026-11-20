"""Opt-in integration against a dedicated, disposable MySQL database.

CHAT_TEST_DB_URL must name reproproof_chat_test_*; no account database is cleared.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from reproproof.auth.config import Settings
from reproproof.chat_store import ChatStore, ChatBusyError
from reproproof.conversation_store import Memory, dump
from reproproof.conversation_budget import Quota
from reproproof.migrate_chat_mysql import migrate
from reproproof.mysql_chat_store import MySQLChatStore, TABLES, connect
from reproproof.api import create_app


@unittest.skipUnless(os.environ.get('CHAT_TEST_DB_URL'), 'Set CHAT_TEST_DB_URL for isolated MySQL tests')
class MySQLConversationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {
            'AUTH_DB_URL': os.environ['CHAT_TEST_DB_URL'],
            'AUTH_DB_USERNAME': os.environ.get('CHAT_TEST_DB_USERNAME', 'root'),
            'AUTH_DB_PASSWORD': os.environ.get('CHAT_TEST_DB_PASSWORD', ''),
        }):
            cls.settings = Settings.from_env()
        if not cls.settings.database.startswith('reproproof_chat_test_'):
            raise ValueError('Refusing cleanup outside a dedicated reproproof_chat_test_* database')
        cls.store = MySQLChatStore(cls.settings)

    def setUp(self):
        with closing(connect(self.settings)) as db, db.cursor() as cursor:
            for table in reversed(TABLES):
                if table != 'chat_settings':
                    cursor.execute('DELETE FROM `' + table + '`')
            db.commit()

    def test_messages_projects_privacy_and_reopen(self):
        chat = self.store.create('研究 😀', project_id='b' * 32)['id']
        self.store.append(chat, 'user', '仅使用CPU')
        self.store.append(chat, 'assistant', '答复', result={'provider': 'local'})
        self.store.rename(chat, '新名称')
        self.store.move(chat, 'c' * 32)
        self.assertEqual(self.store.list(project_id='c' * 32)[0]['message_count'], 2)
        with patch('reproproof.mysql_chat_store.schema_statements', side_effect=AssertionError('startup must not require DDL once provisioned')):
            reopened = MySQLChatStore(self.settings)
        self.assertEqual(reopened.get(chat)['messages'][0]['content'], '仅使用CPU')
        self.store.set_trashed(chat, True)
        self.assertIsNone(self.store.get(chat))
        self.assertEqual(self.store.list(trash=True)[0]['id'], chat)
        self.store.set_trashed(chat, False)
        pending = self.store.append(chat, 'assistant', '', status='pending')
        with self.assertRaises(ChatBusyError):
            self.store.set_trashed(chat, True)
        self.store.set_message(pending['id'], '结束', status='completed')
        self.assertEqual(self.store.history_to_context(chat)[-1]['content'], '结束')

    def test_concurrent_retries_and_version_compare_and_swap(self):
        chat = self.store.create()['id']
        memory = Memory(self.store)
        request = uuid.uuid4().hex
        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(lambda _: memory.begin(chat, request, '只用CPU', {'q': '只用CPU'}), range(4)))
        self.assertEqual(sum(new for _, new in receipts), 1)
        self.assertEqual(len(self.store.get(chat)['messages']), 2)
        mid = receipts[0][0]['user_id']
        state = memory.edit(chat, 0, mid, '只用CPU', [{'op': 'add', 'kind': 'constraint', 'quote': 'CPU'}])
        with self.assertRaises(ValueError):
            memory.edit(chat, 0, mid, '只用CPU', [{'op': 'add', 'kind': 'constraint', 'quote': 'CPU'}])
        self.assertEqual(memory.state(chat), state)
        self.assertEqual(memory.state(chat, 0)['items'], [])
        with self.assertRaises(ValueError):
            memory.begin(chat, request, '更改', {'q': '更改'})

    def test_budget_json_scalars_and_rollback(self):
        chat = self.store.create()['id']
        memory = Memory(self.store)
        memory.event(chat, 'owner', 'model', {'basis': 'provider', 'accounted': 17})
        self.store.append(chat, 'assistant', '私有资料', result={'private_input': True})
        with memory.db() as db:
            self.assertIsNotNone(db.execute("SELECT 1 FROM messages WHERE chat_id=? AND json_extract(metadata_json,'$.result.private_input')=1", (chat,)).fetchone())
        memory.event(chat, 'owner', 'research.action', {'artifact_ref': None})
        with memory.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(DISTINCT json_extract(payload,'$.artifact_ref')) FROM cm_event WHERE chat=?", (chat,)).fetchone()[0], 0)
        quota = Quota(memory, chat, 'owner', 4, 1000)
        with quota.ticket(100, 20) as actual:
            view = memory.budget_view(chat, 4, 1000, 32000)
            self.assertEqual(view['inflight_tokens'], 100)
            self.assertEqual(view['provider_tokens'], 17)
            json.dumps(view)  # MySQL SUM returns Decimal unless normalized.
            actual.update(tokens=31, sent=True)
        self.assertEqual(memory.budget_view(chat, 4, 1000, 32000)['inflight_tokens'], 0)
        with self.assertRaisesRegex(ValueError, 'rollback'):
            with memory.db(True) as db:
                db.execute('INSERT INTO cm_owner VALUES(?,?)', ('rollback', 1))
                raise ValueError('rollback')
        with memory.db() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM cm_owner WHERE id=?', ('rollback',)).fetchone())

    def fixture(self, path):
        store = ChatStore(path)
        memory = Memory(store)
        chat = store.create('迁移原文 😀', project_id='b' * 32)['id']
        turn, _ = memory.begin(chat, 'a' * 32, '只用CPU', {'q': '只用CPU'})
        store.set_message(turn['assistant_id'], '已登记', status='completed')
        state = memory.edit(chat, 0, turn['user_id'], '只用CPU', [{'op': 'add', 'kind': 'constraint', 'quote': 'CPU'}])
        with memory.db(True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS chat_privacy(chat_id TEXT PRIMARY KEY,private_input INT)')
            db.execute('CREATE TABLE IF NOT EXISTS cm_reserve(chat TEXT,owner TEXT,cap INT,tokens INT,PRIMARY KEY(chat,owner))')
            db.execute('CREATE TABLE IF NOT EXISTS cm_inflight_detail(ticket TEXT PRIMARY KEY,pid INT,run TEXT,input_bound INT)')
            db.execute('INSERT INTO chat_privacy VALUES(?,1)', (chat,))
            db.execute('INSERT INTO cm_summary VALUES(?,?,?,?,?)', (chat, 1, 1, 1, dump({'notes': '早期摘要', 'sources': [turn['user_id']]})))
            db.execute('INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)', ('d'*32, chat, 'session-test', 1, 'completed', '完成', 'rev-0001', 'a'*32, turn['assistant_id'], '{}', 123.5))
            db.execute('INSERT INTO cm_observation VALUES(?,?,?,?,?,?,?)', (chat, 'd'*32, 'session-test', 'rev-0001', 1, 'artifact://引用', 1))
        return chat, state, turn

    def test_sqlite_migration_preserves_context_ids_order_and_references(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'chat.sqlite'
            chat, state, turn = self.fixture(source)
            before = source.read_bytes()
            report = migrate(source, self.settings, dry_run=True)
            self.assertEqual(report['tables']['messages']['rows'], 2)
            result = migrate(source, self.settings)
            self.assertEqual(result['mode'], 'imported')
            self.assertEqual(source.read_bytes(), before)
            memory = Memory(self.store)
            self.assertEqual(memory.state(chat), state)
            self.assertEqual(memory.summary(chat)['data']['notes'], '早期摘要')
            self.assertEqual(memory.tasks(chat)[0]['sid'], 'session-test')
            self.assertEqual(memory.recent_deliveries(chat)[0]['answer'], '已登记')
            self.assertEqual(memory.context(chat, turn['user_id'], '追问')['artifact_index'][0]['ref'], 'artifact://引用')
            self.assertFalse(memory.begin(chat, 'a'*32, '只用CPU', {'q': '只用CPU'})[1])
            self.assertEqual(self.store.list(project_id='b'*32)[0]['id'], chat)
            with self.assertRaisesRegex(ValueError, 'not empty'):
                migrate(source, self.settings)
            self.assertEqual(len(self.store.get(chat)['messages']), 2)

    def test_migration_failure_rolls_back_all_tables(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'chat.sqlite'
            self.fixture(source)
            # cm_item has no source FK in the old schema; importer checks orphans.
            with closing(__import__('sqlite3').connect(source)) as db, db:
                db.execute('UPDATE cm_item SET chat=?', ('f'*32,))
            with self.assertRaisesRegex(ValueError, 'Orphan'):
                migrate(source, self.settings)
            self.assertEqual(self.store.list(), [])
            with closing(self.store._connect()) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM cm_item').fetchone()[0], 0)

    def test_unified_http_and_offline_turn_survive_restart(self):
        s = self.settings
        # Account and conversation repositories coexist in this same database/app.
        with closing(connect(s)) as db, db.cursor() as cursor:
            for filename in ('schema.sql','app_schema.sql'):
                for statement in (Path(__file__).resolve().parents[1] / 'reproproof/auth' / filename).read_text().split(';'):
                    if statement.strip():
                        cursor.execute(statement)
            db.commit()
        env = {'REPROPROOF_CHAT_BACKEND': 'mysql', 'AUTH_DB_URL': f'mysql://{s.host}:{s.port}/{s.database}',
               'AUTH_DB_USERNAME': s.username, 'AUTH_DB_PASSWORD': s.password}
        base = 'http://127.0.0.1:8765'
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, env):
            with TestClient(create_app(out=Path(temp), auth_required=False), base_url=base, headers={'Origin': base}) as client:
                phone = '199' + str(uuid.uuid4().int % 100000000).zfill(8)
                account = {'phone': phone, 'password': 'test-pass-123', 'confirmPassword': 'test-pass-123'}
                registered = client.post('/api/auth/register', json=account)
                self.assertEqual(registered.status_code, 201, registered.text)
                logged_in = client.post('/api/auth/login', json={'phone': phone, 'password': account['password']})
                self.assertEqual(logged_in.status_code, 200, logged_in.text)
                identity = client.get('/api/auth/me', headers={'Authorization': 'Bearer ' + logged_in.json()['accessToken']})
                self.assertEqual(identity.json()['id'], registered.json()['id'])
                chat = client.post('/api/chats', json={'title': 'HTTP 测试'}).json()['id']
                payload = dict(chat_id=chat, request_id=uuid.uuid4().hex, question='你好',
                               provider='offline', mode='agent', sources=[], cases=[], max_actions=2, max_experiments=1)
                first = client.post('/api/turns', json=payload)
                self.assertEqual(first.status_code, 200, first.text)
                self.assertEqual(client.post('/api/turns', json=payload).json(), first.json())
                self.assertIn('/api/auth/login', client.get('/openapi.json').json()['paths'])
            with TestClient(create_app(out=Path(temp), auth_required=False), base_url=base) as client:
                saved = client.get('/api/chats/' + chat)
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(len(saved.json()['messages']), 2)
            self.assertFalse((Path(temp) / 'chat-history.sqlite').exists())


if __name__ == '__main__':
    unittest.main()
