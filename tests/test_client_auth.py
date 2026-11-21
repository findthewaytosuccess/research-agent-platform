"""Application authentication, BYOK authorization and cross-user isolation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
from datetime import timedelta
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from reproproof.api import create_app
from reproproof.auth.access import Access, active_access, bound, ContextExecutor
from reproproof.auth.config import Settings
from reproproof.auth.database import Database
from reproproof.auth.model_gateway import connection_settings
from reproproof.auth.security import token_hash
from reproproof.auth.service import AuthError, now
from reproproof.conversation_store import dump

BASE = 'http://127.0.0.1:8765'
SECRET = 'test-only-stable-identity-secret-123456789'


class PublicBoundaryTests(unittest.TestCase):
    def test_other_model_services_are_not_implicitly_authorized(self):
        from reproproof.vision_review import vision_configuration
        from reproproof.jev import classify_jev
        access=Access('a'*32,'api_key','deepseek','deepseek-flash','b'*64)
        with bound(access), patch.dict(os.environ,{'LOCAL_VISION_BASE_URL':'http://127.0.0.1:8000/v1','LOCAL_VISION_MODEL_NAME':'other-model','TYPESAFE_API_KEY':'must-not-use'}):
            self.assertFalse(vision_configuration()['available'])
            with self.assertRaises(AuthError):classify_jev('测试')

    def test_anonymous_cannot_read_or_submit_agent_resources(self):
        client = TestClient(create_app(), base_url=BASE, headers={'Origin': BASE})
        for path in ('/api/chats', '/api/models', '/api/catalog', '/api/library', '/api/auth/me', '/artifacts/study/private.md'):
            self.assertEqual(client.get(path).status_code, 401, path)
        self.assertEqual(client.post('/api/turns', json={}).status_code, 401)
        self.assertEqual(client.get('/', follow_redirects=False).headers['location'], '/login')
        page = client.get('/login')
        self.assertEqual(page.status_code, 200)
        self.assertIn('API Key 登录', page.text)
        self.assertEqual(client.get('/static/login.js').status_code, 200)
        self.assertEqual(client.post('/api/auth/api-key/login', json={'apiKey':'bad'}).status_code, 400)


@unittest.skipUnless(os.getenv('CLIENT_AUTH_TEST_DB_URL'), 'Set CLIENT_AUTH_TEST_DB_URL to an isolated MySQL database')
class ClientAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {'AUTH_DB_URL': os.environ['CLIENT_AUTH_TEST_DB_URL'],
                                   'AUTH_DB_USERNAME': os.getenv('CLIENT_AUTH_TEST_DB_USERNAME', 'root'),
                                   'AUTH_DB_PASSWORD': os.getenv('CLIENT_AUTH_TEST_DB_PASSWORD', '')}):
            cls.settings = Settings.from_env()
        if not cls.settings.database.startswith('reproproof_chat_test_'):
            raise ValueError('Tests require a dedicated reproproof_chat_test_* database')
        cls.database = Database(cls.settings)
        root = Path(__file__).resolve().parents[1]
        with cls.database.transaction() as db, db.cursor() as cursor:
            for name in ('schema.sql', 'app_schema.sql'):
                for statement in (root/'reproproof/auth'/name).read_text(encoding='utf-8').split(';'):
                    if statement.strip():
                        cursor.execute(statement)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        s = self.settings
        self.environment = patch.dict(os.environ, {'AUTH_DB_URL':f'mysql://{s.host}:{s.port}/{s.database}',
            'AUTH_DB_USERNAME':s.username, 'AUTH_DB_PASSWORD':s.password, 'REPROPROOF_CHAT_BACKEND':'mysql',
            'LOCAL_MODEL_NAME':'qwen-test', 'LOCAL_BASE_URL':'http://127.0.0.1:8000/v1', 'LOCAL_API_KEY':'managed-test-key',
            'DEEPSEEK_API_KEY':'server-key-must-never-be-used'})
        self.environment.start(); self.addCleanup(self.environment.stop)
        def verify(key):
            if key.startswith('sk-invalid'):
                raise AuthError(401, 'INVALID_API_KEY', 'Key 无效')
            return ['deepseek-flash']
        self.app = create_app(out=Path(self.temp.name), auth_settings=s, key_verifier=verify, identity_secret=SECRET)
        self.client = TestClient(self.app, base_url=BASE, headers={'Origin':BASE})
        self.client.__enter__(); self.addCleanup(self.client.__exit__, None, None, None)

    def key_login(self, key=None):
        key = key or 'sk-test-' + uuid.uuid4().hex
        result = self.client.post('/api/auth/api-key/login', json={'apiKey':key})
        self.assertEqual(result.status_code, 200, result.text)
        return key, result.json(), {'Authorization':'Bearer '+result.json()['accessToken']}

    def phone_login(self):
        phone = '199' + str(uuid.uuid4().int % 100000000).zfill(8)
        body = {'phone':phone, 'password':'test-pass-123', 'confirmPassword':'test-pass-123'}
        self.assertEqual(self.client.post('/api/auth/register', json=body).status_code, 201)
        result = self.client.post('/api/auth/login', json={'phone':phone,'password':body['password']})
        self.assertEqual(result.status_code,200,result.text)
        return body, result.json(), {'Authorization':'Bearer '+result.json()['accessToken']}

    def test_phone_and_key_have_distinct_model_permissions(self):
        body, user, headers = self.phone_login()
        self.assertEqual(user['user']['loginType'], 'phone')
        self.assertEqual(self.client.get('/api/models',headers=headers).json()['models'][0]['provider'], 'local')
        chat = self.client.post('/api/chats',headers=headers,json={}).json()['id']
        forbidden = dict(chat_id=chat,request_id=uuid.uuid4().hex,question='test',provider='deepseek',sources=[],cases=[],max_actions=1,max_experiments=0)
        self.assertEqual(self.client.post('/api/turns',headers=headers,json=forbidden).status_code,403)
        _, keyuser, keyheaders = self.key_login()
        self.assertNotEqual(user['user']['principalId'],keyuser['user']['principalId'])
        self.assertEqual(self.client.get('/api/models',headers=keyheaders).json()['models'][0]['provider'],'deepseek')
        self.assertEqual(self.client.post('/api/mcp/config',headers=keyheaders,json={'config':{}}).status_code,403)
        self.assertEqual(self.client.put('/api/auth/password',headers=keyheaders,json={'oldPassword':'test-pass-123','newPassword':'new-pass-123','confirmPassword':'new-pass-123'}).status_code,403)

    def test_chats_context_jobs_projects_and_artifacts_are_private(self):
        _, a, ah = self.key_login()
        chat = self.client.post('/api/chats',headers=ah,json={'title':'A private question'}).json()['id']
        access,_ = self.app.state.sessions.resolve(token_hash(a['accessToken']))
        workspace = self.app.state.workspaces.items[access.principal_id]
        workspace.chat_store.append(chat,'user','A private message')
        jobid = uuid.uuid4().hex
        workspace.jobs[jobid] = dict(id=jobid,chat_id=chat,status='completed',message='A only',started=1,finished=2)
        folder=workspace.out/'study-test';folder.mkdir();(folder/'research.md').write_text('A private result',encoding='utf-8')
        self.assertEqual(self.client.get('/artifacts/study-test/research.md',headers=ah).status_code,200)
        _, b, bh = self.key_login()
        self.assertEqual(self.client.get('/api/chats',headers=bh).json()['chats'],[])
        for path in ('/api/chats/'+chat,'/api/conversations/'+chat+'/state','/api/conversations/'+chat+'/recall','/api/jobs/'+jobid,'/artifacts/study-test/research.md'):
            self.assertEqual(self.client.get(path,headers=bh).status_code,404,path)
        self.assertEqual(self.client.post('/api/chats/'+chat+'/rename',headers=bh,json={'title':'attack'}).status_code,400)
        self.assertEqual(self.client.get('/api/chats/'+chat,headers=ah).json()['messages'][0]['content'],'A private message')
        # Identical titles or project identifiers do not grant access to A's SQLite library.
        project=self.client.post('/api/library/folders',headers=ah,json={'name':'A project'}).json()
        self.assertNotIn(project.get('id'),str(self.client.get('/api/library/folders',headers=bh).json()))

    def test_each_background_context_uses_its_own_key(self):
        ka, a, _ = self.key_login(); kb, b, _ = self.key_login()
        aa,_ = self.app.state.sessions.resolve(token_hash(a['accessToken']))
        ab,_ = self.app.state.sessions.resolve(token_hash(b['accessToken']))
        with ContextExecutor(max_workers=2) as pool:
            with bound(aa): fa=pool.submit(connection_settings,'deepseek')
            with bound(ab): fb=pool.submit(connection_settings,'deepseek')
            self.assertEqual(fa.result().key,ka);self.assertEqual(fb.result().key,kb)
        self.assertEqual(os.environ['DEEPSEEK_API_KEY'],'server-key-must-never-be-used')
        # A library worker without a copied context cannot fall back to server keys.
        with self.assertRaises(AuthError):connection_settings('deepseek')
        with bound(aa):
            with self.assertRaises(AuthError):connection_settings('local')
        with self.database.transaction() as db,db.cursor() as cursor:
            for table in ('auth_key_identity','auth_app_session'):
                cursor.execute('SELECT * FROM '+table)
                encoded=str(cursor.fetchall());self.assertNotIn(ka,encoded);self.assertNotIn(kb,encoded)

    def test_streaming_turn_calls_the_authenticated_users_provider(self):
        key, user, headers = self.key_login()
        chat = self.client.post('/api/chats', headers=headers, json={}).json()['id']
        calls=[]
        class Completion(io.BytesIO):
            headers={'Content-Type':'application/json'}
        class Opener:
            def open(inner, request, **kwargs):
                body=json.loads(request.data)
                calls.append((request.full_url,request.get_header('Authorization'),body['model']))
                value={'model':body['model'],'choices':[{'message':{'content':dump({'action':'respond','reply':'测试模型答复','changes':[]})},'finish_reason':'stop'}], 'usage':{'total_tokens':25}}
                return Completion(json.dumps(value).encode())
        payload=dict(chat_id=chat,request_id=uuid.uuid4().hex,question='解释测量误差的来源。',provider='deepseek',mode='agent',network=False,embedding='lexical',sources=[],cases=[],max_actions=2,max_experiments=0)
        with patch('reproproof.planner.request.build_opener',return_value=Opener()):
            response=self.client.post('/api/turns',headers={**headers,'Accept':'application/x-ndjson'},json=payload)
        self.assertEqual(response.status_code,200,response.text)
        frames=[json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(frames[-1]['event'],'done',frames)
        self.assertEqual(frames[-1]['receipt']['reply'],'测试模型答复',frames)
        self.assertTrue(calls)
        self.assertTrue(all(auth=='Bearer '+key and model=='deepseek-flash' for _,auth,model in calls))
        self.assertEqual(len(self.client.get('/api/chats/'+chat,headers=headers).json()['messages']),2)

    def test_concurrent_first_login_with_same_key_has_one_identity(self):
        key='sk-concurrent-'+uuid.uuid4().hex
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=list(pool.map(lambda _:self.app.state.sessions.key_login(key),range(3)))
        self.assertEqual(len({v['user']['principalId'] for v in results}),1)
        self.assertEqual(len({v['accessToken'] for v in results}),3)

    def test_historical_import_requires_an_explicit_owner_and_remains_private(self):
        from reproproof.chat_store import ChatStore
        from reproproof.conversation_store import Memory
        from reproproof.migrate_chat_mysql import migrate
        from reproproof.mysql_chat_store import MySQLChatStore
        _,a,ah=self.key_login();_,b,bh=self.key_login()
        owner=a['user']['principalId']
        source=Path(self.temp.name)/'legacy.sqlite'
        legacy=ChatStore(source);memory=Memory(legacy)
        chat=legacy.create('历史研究')['id']
        turn,_=memory.begin(chat,uuid.uuid4().hex,'只用CPU',{'question':'只用CPU'})
        legacy.set_message(turn['assistant_id'],'已登记',status='completed')
        before=memory.edit(chat,0,turn['user_id'],'只用CPU',[{'op':'add','kind':'constraint','quote':'CPU'}])
        # B already has messages with sequence 1. Import preserves A's original
        # sequence and rowid without conflicts across principal-scoped keys.
        store_b=MySQLChatStore(self.settings,principal_id=b['user']['principalId'])
        bc=store_b.create()['id'];store_b.append(bc,'user','B data')
        report=migrate(source,self.settings,principal_id=owner)
        self.assertEqual(report['mode'],'imported')
        self.assertEqual(self.client.get('/api/chats/'+chat,headers=ah).status_code,200)
        self.assertEqual(self.client.get('/api/chats/'+chat,headers=bh).status_code,404)
        state=self.client.get('/api/conversations/'+chat+'/state',headers=ah).json()
        self.assertEqual({'version':state['version'],'items':state['items']},before)
        with self.assertRaisesRegex(ValueError,'not empty'):migrate(source,self.settings,principal_id=owner)

    def test_relogin_key_recovers_identity_and_logout_revokes_credential(self):
        key, first, headers=self.key_login()
        chat=self.client.post('/api/chats',headers=headers,json={}).json()['id']
        _, second, nextheaders=self.key_login(key)
        self.assertEqual(first['user']['principalId'],second['user']['principalId'])
        self.assertEqual(self.client.get('/api/chats/'+chat,headers=nextheaders).status_code,200)
        access,_=self.app.state.sessions.resolve(token_hash(first['accessToken']))
        self.assertEqual(self.client.post('/api/auth/logout',headers=headers).status_code,204)
        self.assertEqual(self.client.get('/api/chats',headers=headers).status_code,401)
        with self.assertRaises(AuthError):access.credential()
        self.assertEqual(self.client.get('/api/chats',headers=nextheaders).status_code,200)

    def test_password_change_and_cookie_csrf(self):
        body, user, headers=self.phone_login()
        cookie=self.client.cookies.get('reproproof_session');self.assertTrue(cookie)
        rejected=self.client.post('/api/chats',json={},headers={'Origin':'https://outside.example'})
        self.assertEqual(rejected.status_code,403)
        changed=self.client.put('/api/auth/password',headers=headers,json={'oldPassword':body['password'],'newPassword':'new-pass-123','confirmPassword':'new-pass-123'})
        self.assertEqual(changed.status_code,204,changed.text)
        self.assertEqual(self.client.get('/api/chats',headers=headers).status_code,401)

    def test_queued_job_restores_original_authorization_and_rejects_revocation(self):
        key,a,ah=self.key_login()
        chat=self.client.post('/api/chats',headers=ah,json={}).json()['id']
        aa,_=self.app.state.sessions.resolve(token_hash(a['accessToken']))
        workspace=self.app.state.workspaces.items[aa.principal_id]
        turn,_=workspace.conversation.mem.begin(chat,uuid.uuid4().hex,'research',{})
        jobid=uuid.uuid4().hex
        row=dict(id=jobid,chat=chat,assistant_id=turn['assistant_id'],config=dump({'_auth':aa.snapshot()}))
        _,b,_=self.key_login();ab,_=self.app.state.sessions.resolve(token_hash(b['accessToken']))
        with patch.object(workspace.conversation,'_work',side_effect=lambda _:active_access.get().credential()) as work:
            with bound(ab):
                future=workspace.executor.submit(workspace.conversation.work,row)
            self.assertEqual(future.result(),key);self.assertEqual(work.call_count,1)
        with workspace.conversation.mem.db(True) as db:
            db.execute('INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)',(jobid,chat,'sid',0,'queued','waiting',None,turn['request'],turn['assistant_id'],row['config'],1.0))
        workspace.jobs[jobid]={'status':'queued'}
        self.client.post('/api/auth/logout',headers=ah)
        with patch.object(workspace.conversation,'_work') as work, bound(ab):
            workspace.executor.submit(workspace.conversation.work,row).result()
            work.assert_not_called()
        self.assertEqual(workspace.conversation.mem.tasks(chat)[0]['status'],'interrupted')
        legacy_job=uuid.uuid4().hex
        workspace.jobs[legacy_job]={'status':'queued'}
        with patch('reproproof.agent.run_agent') as agent, bound(aa):
            workspace.execute_job(legacy_job,{'mode':'agent','chat_id':chat,'assistant_message_id':turn['assistant_id']})
            agent.assert_not_called()
        self.assertEqual(workspace.jobs[legacy_job]['status'],'failed')

    def test_vault_loss_requires_relogin_and_invalid_key_fails(self):
        _,user,headers=self.key_login()
        self.app.state.sessions.vault.items.clear()
        response=self.client.get('/api/chats',headers=headers)
        self.assertEqual(response.status_code,401)
        self.assertEqual(response.json()['code'],'MODEL_CREDENTIAL_EXPIRED')
        response=self.client.post('/api/auth/api-key/login',json={'apiKey':'sk-invalid-'+uuid.uuid4().hex})
        self.assertEqual(response.status_code,401)


if __name__=='__main__':unittest.main()
