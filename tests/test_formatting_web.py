"""Real HTTP/SQLite/source resolution, with an explicit formatting-tool stub."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_writing_web import temporary_server, wait_job, research_payload


def source(out,name='writing-public',private=False):
    folder=out/name;folder.mkdir(parents=True)
    manuscript={'title':'Public format transport fixture','language':'en','authors':[],
                'abstract':'A transport fixture, not a scientific manuscript.',
                'sections':[{'heading':'Scope','paragraphs':['No experiment is asserted.']}],
                'references':[],'figures':[],'tables':[]}
    (folder/'manuscript.json').write_text(json.dumps(manuscript),encoding='utf-8')
    if private is not None:(folder/'writing-result.json').write_text(json.dumps({'private_input':private}),encoding='utf-8')
    return folder


def worker_stub(calls):
    def run(request,source_run,out,provider='offline',progress=None):
        calls.append({'request':request,'source':str(source_run),'provider':provider})
        if progress:progress({'stage':'load_skill','status':'completed','message':'Skill test boundary'})
        folder=out/('formatting-stub-'+str(len(calls)));folder.mkdir()
        shutil.copyfile(Path(source_run)/'manuscript.json',folder/'manuscript.json')
        (folder/'attempt-1').mkdir();(folder/'final').mkdir()
        # These bytes are test doubles; no DOCX/PDF export is claimed.
        (folder/'attempt-1/manuscript.docx').write_bytes(b'failed test attempt')
        final=folder/'final/manuscript.docx';final.write_bytes(b'final test artifact')
        report=folder/'formatting-report.md';report.write_text('Formatting transport stub only.',encoding='utf-8')
        result={'study_dir':str(folder),'status':'needs_review','scientific_status':'author_review_required',
                'provider':provider,'answer':'工具调用测试完成。','report':str(report),'private_input':provider=='offline',
                'skill':{'id':'research-paper-typography'},'checks':{'status':'passed'},'paths':{'docx':str(final)}}
        (folder/'formatting-result.json').write_text(json.dumps(result),encoding='utf-8')
        return result
    return run


class FormattingWebTests(unittest.TestCase):
    def test_catalog_sources_default_private_and_path_constraints(self):
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            public=source(server.out);private=source(server.out,'writing-private',private=None)
            source(server.out,'clean-validation-copy/writing-excluded',False)
            code,data=request('/api/manuscripts');self.assertEqual(code,200)
            entries={item['id']:item for item in data['manuscripts']}
            self.assertFalse(entries[public.name]['private_input'])
            self.assertTrue(entries[private.name]['private_input'])
            self.assertNotIn('clean-validation-copy/writing-excluded',entries)
            for target in ('../writing-public',str(public),'writing-public/../../outside'):
                code,_=request('/api/formatting/jobs',{'request':'调整论文排版','source_run':target,'provider':'offline'})
                self.assertEqual(code,400)
            self.assertEqual(server.jobs,{})

    def test_direct_jobs_keep_private_source_local_and_return_final_artifact(self):
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            private=source(server.out,'writing-private',True);calls=[]
            with patch('reproproof.formatting_agent.format_manuscript',side_effect=worker_stub(calls)) as worker:
                code,_=request('/api/formatting/jobs',{'request':'标题黑色宋体，白底三线表','source_run':private.name,'provider':'deepseek'})
                self.assertEqual(code,400);worker.assert_not_called();self.assertEqual(server.chat_store.list(),[])
                code,job=request('/api/formatting/jobs',{'request':'标题黑色宋体，白底三线表','source_run':private.name,'provider':'auto'})
                self.assertEqual(code,202);result=wait_job(request,job['id']);self.assertEqual(result['status'],'completed')
            self.assertEqual(calls[0]['provider'],'offline');self.assertEqual(calls[0]['source'],str(private))
            self.assertTrue(server.chat_is_private(job['chat_id']))
            self.assertIn('机器检查通过',result['result']['answer']);self.assertIn('作者审阅',result['result']['answer'])
            docx=[item for item in result['artifacts'] if item['name'].endswith('.docx')]
            self.assertEqual(docx[0]['name'],'final/manuscript.docx')
            _,chat=request('/api/chats/'+job['chat_id'])
            self.assertEqual(chat['messages'][-1]['result']['manuscript_run'],'formatting-stub-1')
            self.assertEqual(chat['messages'][-1]['result']['formatting']['checks']['status'],'passed')

    def test_natural_followup_resolves_only_current_chat(self):
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            public=source(server.out);_,first=request('/api/chats',{'title':'first'});_,other=request('/api/chats',{'title':'other'})
            server.chat_store.append(first['id'],'assistant','Earlier manuscript.',result={'study_dir':str(public),'status':'draft_ready'},status='completed')
            captured=[]
            def agent_stub(question,out,**kwargs):
                captured.append(kwargs.get('manuscript_run'))
                folder=out/('agent-stub-'+str(len(captured)));folder.mkdir()
                report=folder/'research.md';report.write_text('transport stub',encoding='utf-8')
                return {'study_dir':str(folder),'report':str(report),'status':'needs_clarification','provider':'offline'}
            with patch('reproproof.agent.run_agent',side_effect=agent_stub):
                for chat in (first,other):
                    code,job=request('/api/jobs',research_payload(chat['id'],question='把刚才文稿改为白底三线表',provider='offline'))
                    self.assertEqual(code,202);self.assertEqual(wait_job(request,job['id'])['status'],'completed')
            self.assertEqual(captured,[str(public),None])
            _,chat=request('/api/chats/'+first['id'])
            self.assertEqual(chat['messages'][0]['result']['manuscript_run'],public.name)

    def test_template_followup_finds_private_manuscript_without_typography_keyword(self):
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            private=source(server.out,'writing-private',True);_,chat=request('/api/chats',{'title':'template switch'})
            server.chat_store.append(chat['id'],'assistant','Earlier manuscript.',result={'study_dir':str(private),'status':'draft_ready'},status='completed')
            captured=[]
            def boundary(question,out,**kwargs):captured.append(kwargs);raise ValueError('explicit execution-boundary stub')
            with patch('reproproof.agent.run_agent',side_effect=boundary):
                code,job=request('/api/jobs',research_payload(chat['id'],question='切换到ACL匿名模板',provider='auto',network=True,template_id='acl-2026'))
                self.assertEqual(code,202);wait_job(request,job['id'])
            self.assertEqual(captured[0]['manuscript_run'],str(private))
            self.assertEqual(captured[0]['template_id'],'acl-2026')
            self.assertEqual(captured[0]['provider'],'offline');self.assertFalse(captured[0]['network'])

    def test_private_natural_target_disables_external_outlets_before_agent(self):
        with TemporaryDirectory() as tmp, temporary_server(Path(tmp)) as (server,request):
            private=source(server.out,'writing-private',True);_,chat=request('/api/chats',{'title':'private formatting'})
            captured=[]
            def failing_agent(question,out,**kwargs):captured.append(kwargs);raise ValueError('intentional transport failure')
            with patch('reproproof.agent.run_agent',side_effect=failing_agent) as agent:
                code,_=request('/api/jobs',research_payload(chat['id'],question='排版这篇文稿',manuscript_run=private.name,provider='deepseek'))
                self.assertEqual(code,400);agent.assert_not_called()
                code,job=request('/api/jobs',research_payload(chat['id'],question='排版这篇文稿',manuscript_run=private.name,provider='auto',intent_provider='jev',network=True))
                self.assertEqual(code,202);self.assertEqual(wait_job(request,job['id'])['status'],'failed')
            self.assertEqual(captured[0]['provider'],'offline');self.assertFalse(captured[0]['network'])
            self.assertEqual(captured[0]['intent_provider'],'offline');self.assertEqual(captured[0]['mcp_servers'],[])
            self.assertTrue(server.chat_is_private(chat['id']))
