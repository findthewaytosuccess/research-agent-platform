import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import shutil
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from reproproof.web import WorkbenchServer, chat_answer, artifact_name

ROOT=Path(__file__).resolve().parents[1]


@contextmanager
def temporary_server(out):
    server=WorkbenchServer(ROOT,out,0, auth_required=False)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    def request(path,value=None):
        req=Request(base+path,data=json.dumps(value).encode() if value is not None else None,
                    headers={'Content-Type':'application/json','Origin':base})
        try:
            with urlopen(req,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as exc:return exc.code,json.load(exc)
    try:yield server,request
    finally:server.shutdown();thread.join();server.server_close()


def wait_job(request,job_id):
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        _,job=request('/api/jobs/'+job_id)
        if job['status'] in {'failed','completed'}:return job
        time.sleep(.01)
    raise AssertionError('job did not finish')


def research_payload(chat_id,**extra):
    return {'question':'继续分析当前问题','sources':[],'cases':[],'max_actions':16,'max_experiments':2,
            'mode':'agent','provider':'deepseek','network':False,'embedding':'lexical','chat_id':chat_id,**extra}


class WritingWebTests(unittest.TestCase):
    def test_failed_private_writing_keeps_history_private_after_restart(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            with temporary_server(out) as (server,request):
                _,idea=request('/api/ideas/create',{'title':'CONFIDENTIAL_IDEA_TITLE','hypothesis':'private mechanism'})
                with patch('reproproof.manuscript.write_paper',side_effect=ValueError('synthetic export failure')):
                    code,job=request('/api/writing/jobs',{'idea_id':idea['id'],'provider':'offline','formats':['latex'],'diagram_engine':'none'})
                    self.assertEqual(code,202)
                    failed=wait_job(request,job['id'])
                    self.assertEqual(failed['status'],'failed')
                chat_id=job['chat_id']
                self.assertTrue(server.chat_is_private(chat_id))
                self.assertIn('CONFIDENTIAL_IDEA_TITLE',server.chat_store.get(chat_id)['messages'][0]['content'])
            with temporary_server(out) as (server,request):
                self.assertTrue(server.chat_is_private(chat_id))
                observed=[]
                def agent_stub(question,out,**kwargs):
                    observed.append(kwargs['conversation'])
                    folder=out/'agent-public-stub';folder.mkdir()
                    report=folder/'research.md';report.write_text('public response',encoding='utf-8')
                    return {'study_dir':str(folder),'report':str(report),'provider':'deepseek','status':'completed'}
                with patch('reproproof.agent.run_agent',side_effect=agent_stub):
                    code,job=request('/api/jobs',research_payload(chat_id))
                    self.assertEqual(code,202)
                    self.assertEqual(wait_job(request,job['id'])['status'],'completed')
                self.assertEqual(observed,[[]])
                self.assertTrue(server.chat_is_private(chat_id))

    def test_natural_private_idea_is_gated_and_failed_submission_stays_private(self):
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            _,idea=request('/api/ideas/create',{'title':'private natural idea'})
            _,chat=request('/api/chats',{'title':'private study'})
            with patch('reproproof.agent.run_agent',side_effect=ValueError('synthetic failure')) as route:
                code,_=request('/api/jobs',research_payload(chat['id'],idea_id=idea['id']))
                self.assertEqual(code,400);route.assert_not_called();self.assertEqual(server.jobs,{})
                code,job=request('/api/jobs',research_payload(chat['id'],provider='auto',idea_id=idea['id']))
                self.assertEqual(code,202)
                self.assertEqual(wait_job(request,job['id'])['status'],'failed')
            self.assertTrue(server.chat_is_private(chat['id']))
            # An explicitly selected remote classifier must not receive private
            # history even if the generation provider is local.
            captured=[]
            def route_stub(question,out,**kwargs):
                captured.append(kwargs['conversation'])
                folder=out/('agent-context-stub-'+str(len(captured)));folder.mkdir()
                report=folder/'research.md';report.write_text('safe response',encoding='utf-8')
                return {'study_dir':str(folder),'report':str(report),'provider':'local','status':'completed'}
            code,_=request('/api/mcp/config',{'config':{'version':1,'servers':{'demo':{
                'transport':'stdio','command':'{python}','args':['-m','reproproof.mcp_demo_server'],
                'enabled':True,'allowed_tools':['mean'],'auto_tools':['mean']}}}})
            self.assertEqual(code,200)
            with patch('reproproof.agent.run_agent',side_effect=route_stub):
                for options in ({'intent_provider':'jev'},{'intent_provider':'auto'},
                                {'network':True},{'mcp_servers':['demo']}):
                    with self.subTest(options=options):
                        code,job=request('/api/jobs',research_payload(chat['id'],provider='local',**options))
                        self.assertEqual(code,202);self.assertEqual(wait_job(request,job['id'])['status'],'completed')
                        self.assertEqual(captured[-1],[])
                # With every external outlet disabled, private local follow-up
                # remains useful and keeps its existing bounded context.
                code,job=request('/api/jobs',research_payload(chat['id'],provider='local',intent_provider='model',network=False))
                self.assertEqual(code,202);self.assertEqual(wait_job(request,job['id'])['status'],'completed')
                self.assertTrue(captured[-1])

    def test_evidence_picker_includes_general_bundles_excludes_clean_copies(self):
        from reproproof.engine import run_case
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            agent=run_case(ROOT/'examples/ode/pass.json',server.out/'agent-test/experiment/checks')
            legacy=run_case(ROOT/'examples/table/mean.json',server.out/'study-test/checks')
            clone=server.out/'clean-validation-test/study-test/checks'/Path(legacy['run_dir']).name
            shutil.copytree(legacy['run_dir'],clone)
            fake=server.out/'fake-receipt';fake.mkdir();(fake/'receipt.json').write_text('{}',encoding='utf-8')
            code,data=request('/api/evidence-runs');self.assertEqual(code,200)
            listed={row['path'] for row in data['runs']}
            self.assertIn(agent['run_dir'],listed);self.assertIn(legacy['run_dir'],listed)
            self.assertNotIn(str(clone),listed);self.assertNotIn(str(fake),listed)

    def test_writing_state_labels_are_readable_and_final_artifacts_are_explicit(self):
        record={'status':'draft_ready','answer':'已生成文稿。','audit':{'latex_compile_status':'compiled','docx_layout_status':'rendered_pending_visual_review'}}
        for result in (record,{'writing':record}):
            text=chat_answer(result,ROOT,'')
            self.assertIn('PDF已编译',text)
            self.assertIn('待检查版式',text)
            self.assertNotIn('rendered_pending_visual_review',text)
        self.assertTrue(artifact_name('writing-failure.json'))
        self.assertTrue(artifact_name('manuscript-latex.zip'))
        self.assertTrue(artifact_name('visual-review.json'))
        self.assertFalse(artifact_name('arbitrary-secret.zip'))

    def test_idea_create_update_privacy_and_tool_inventory(self):
        with TemporaryDirectory() as tmp:
            server=WorkbenchServer(ROOT,Path(tmp),0, auth_required=False);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            def request(path,value=None):
                req=Request(base+path,data=json.dumps(value).encode() if value is not None else None,
                            headers={'Content-Type':'application/json','Origin':base})
                try:
                    with urlopen(req,timeout=5) as r:return r.status,json.load(r)
                except HTTPError as e:return e.code,json.load(e)
            try:
                code,idea=request('/api/ideas/create',{'title':'私有科研想法'})
                self.assertEqual(code,201);self.assertFalse(idea['allow_remote'])
                code,updated=request('/api/ideas/update',{'idea_id':idea['id'],'hypothesis':'拟检验'});self.assertEqual(updated['version'],2)
                code,rows=request('/api/ideas');self.assertEqual(len(rows['ideas']),1)
                code,_=request('/api/writing/jobs',{'idea_id':idea['id'],'provider':'deepseek','formats':['latex']});self.assertEqual(code,400)
                self.assertEqual(server.jobs,{})
                code,inventory=request('/api/tools');self.assertEqual(code,200)
                self.assertIn('matplotlib',[t['name'] for t in inventory['tools']])
                code,_=request('/api/figures/plot',{'spec':{'kind':'line','csv_path':'C:/outside/private.csv'}});self.assertEqual(code,400)
            finally:server.shutdown();thread.join();server.server_close()
