"""Fault injection at model/compiler boundaries; never billed model tests."""
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from urllib.error import HTTPError

from reproproof.authoring_loop import ValidatedLoop,LoopBlocked,outline
from reproproof.manuscript import write_paper,_validate_draft,_evidence_sentence
from reproproof.ideas import IdeaStore
from reproproof.planner import live_client,PlanError
from reproproof.latex_runner import compile_latex

class AuthoringLoopTests(unittest.TestCase):
    def test_runtime_discovery_preserves_user_config_and_explicit_override(self):
        from reproproof.authoring_runtime import runtime_paths
        with TemporaryDirectory() as tmp:
            root=Path(tmp);found=root/'new-python.exe';found.write_bytes(b'test path only')
            override=root/'override.exe';override.write_bytes(b'test path only')
            config=root/'.artifact-runtime.json';original=json.dumps({'docx_python':str(root/'missing.exe')});config.write_text(original)
            (root/'.artifact-runtime.discovered.json').write_text(json.dumps({'docx_python':str(found)}))
            with patch('reproproof.authoring_runtime.ROOT',root),patch.dict(os.environ,{},clear=True):
                self.assertEqual(runtime_paths()['docx_python'],str(found))
                with patch.dict(os.environ,{'REPROPROOF_DOCX_PYTHON':str(override)}):self.assertEqual(runtime_paths()['docx_python'],str(override))
            self.assertEqual(config.read_text(),original)
    def test_english_failure_keeps_schedule_conflict(self):
        e={'id':'E1','protocol':{'adapter':'jssp','claim':{'expected':55}},'verification':{'status':'mismatch',
            'metrics':{'conflict_machine':0,'overlap_interval':[21,22],'max_end':55},'reason':'M0 上 J3/op1 与 J2/op3 重叠。'}}
        text=_evidence_sentence(e,'en')
        for token in ['infeasible','mismatch','E1','M0','J3/op1','J2/op3','[21, 22]']:self.assertIn(token,text)

    def test_english_proposal_intent_and_graph_retry(self):
        from reproproof.intent import _offline
        from reproproof.agent import run_agent
        self.assertEqual(_offline('Write an English research proposal from this idea')['intent'],'paper_writing')
        with TemporaryDirectory() as tmp,patch.dict(os.environ,{'REPROPROOF_GRAPH_BACKEND':'sqlite'}):
            root=Path(tmp);idea=IdeaStore(root/'ideas.sqlite').create({'title':'Test proposal'})
            with patch('reproproof.authoring_preflight.preflight',return_value={'status':'blocked','missing':['compiler']}):
                first=run_agent('Write a manuscript based on this idea.',root,provider='offline',idea_id=idea['id'],network=False,
                    embedding='lexical',intent_provider='offline',template_id='ieee-transactions')
            self.assertEqual(first['status'],'blocked')
            def recovered(idea_id,out,**kw):
                folder=Path(out)/'writing-recovered';folder.mkdir();report=folder/'writing-report.md';report.write_text('explicit writing-tool test double')
                return {'study_dir':str(folder),'report':str(report),'answer':'Recovered test double.','status':'completed'}
            with patch('reproproof.manuscript.write_paper',side_effect=recovered) as tool:
                result=run_agent('',resume=first['study_dir'],retry_failed=True)
            self.assertEqual(result['status'],'completed');self.assertEqual(tool.call_count,1)
            self.assertTrue(list(Path(first['study_dir']).glob('result-before-retry-*.json')))
    def test_stop_budget_resume_and_invalidate_changed_evidence(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);calls=[]
            def respond(messages):calls.append(messages);return {'ok':True}
            def validate(raw):
                if raw!={'ok':True}:raise ValueError('schema')
                return raw
            def reject(raw):raise ValueError('unsupported source evidence')
            first=ValidatedLoop(root/'writing-first',{'evidence':1},respond,max_calls=3)
            first.run('one',[],validate)
            with self.assertRaises(LoopBlocked):first.run('two',[],reject)
            self.assertEqual(len(calls),3);self.assertEqual(first.state['status'],'blocked')
            second=ValidatedLoop(root/'writing-second',{'evidence':1},respond)
            second.run('one',[],validate);self.assertEqual(len(calls),3)
            second.run('two',[],validate);self.assertEqual(len(calls),4)
            changed=ValidatedLoop(root/'writing-changed',{'evidence':2},respond)
            changed.run('one',[],validate);self.assertEqual(len(calls),5)
            respond.model='a-different-model'
            model_changed=ValidatedLoop(root/'writing-new-model',{'evidence':1},respond)
            model_changed.run('one',[],validate);self.assertEqual(len(calls),6)

    def test_tampered_cache_cannot_be_reused(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);respond=Mock(return_value={'ok':True});validator=lambda x:x
            first=ValidatedLoop(root/'writing-first',{},respond);first.run('unit',[],validator)
            path=root/'writing-first/writing-loop.json';value=json.loads(path.read_text());value['units']['unit']['result']={'fake':1};path.write_text(json.dumps(value))
            second=ValidatedLoop(root/'writing-second',{},respond);second.run('unit',[],validator)
            self.assertEqual(respond.call_count,2)

    def test_http_failure_is_persisted_without_secrets_or_retries(self):
        with TemporaryDirectory() as tmp,patch.dict(os.environ,{'DEEPSEEK_API_KEY':'secret-sentinel'},clear=True):
            fake=Mock();fake.open.side_effect=HTTPError('https://api.deepseek.com',401,'unauthorized',{},None)
            path=Path(tmp)/'calls.json'
            with patch('reproproof.planner.request.build_opener',return_value=fake):
                _,respond=live_client('deepseek',audit_path=path)
                loop=ValidatedLoop(Path(tmp)/'writing-test',{},respond)
                with self.assertRaises(LoopBlocked):loop.run('section',[],lambda x:x)
            calls=json.loads(path.read_text());self.assertEqual(fake.open.call_count,1)
            self.assertEqual(calls[0]['status'],'failed');self.assertEqual(calls[0]['http_status'],401)
            self.assertNotIn('secret-sentinel',path.read_text())
            self.assertIn('JSON',fake.open.call_args.args[0].data.decode())

    def test_invalid_json_and_truncation_record_real_attempt(self):
        for content,finish,code in [('not json','stop','invalid_json'),('{}','length','output_truncated')]:
            with TemporaryDirectory() as tmp,patch.dict(os.environ,{'LOCAL_MODEL_NAME':'test'},clear=True):
                fake=Mock();fake.open.return_value=io.BytesIO(json.dumps({'choices':[{'message':{'content':content},'finish_reason':finish}]}).encode())
                with patch('reproproof.planner.request.build_opener',return_value=fake):
                    _,respond=live_client('local',audit_path=Path(tmp)/'calls.json')
                    with self.assertRaises(PlanError):respond([])
                self.assertEqual(respond.calls[0]['error_code'],code)

    def test_compiler_retries_only_download_timeout(self):
        with TemporaryDirectory() as tmp:
            timeout=subprocess.TimeoutExpired(['tectonic'],120,output=b'note: downloading font.tfm')
            ok=subprocess.CompletedProcess([],0,b'compiled',b'')
            with patch('reproproof.latex_runner.subprocess.run',side_effect=[timeout,ok]) as run:
                result=compile_latex(['tectonic'],tmp,{})
            self.assertEqual(run.call_count,2);self.assertEqual(result[0]['next_action'],'retry_with_warmed_cache')
            with patch('reproproof.latex_runner.subprocess.run',return_value=subprocess.CompletedProcess([],1,b'Undefined control sequence',b'')) as run:
                with self.assertRaises(ValueError):compile_latex(['tectonic'],tmp,{})
                self.assertEqual(run.call_count,1)

    def test_missing_runtime_blocks_before_remote_model(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);idea=IdeaStore(root/'ideas.sqlite').create({'title':'Public test','allow_remote':True})
            with patch('reproproof.authoring_preflight.preflight',return_value={'status':'blocked','missing':['latex_compiler']}),patch('reproproof.planner.live_client') as model:
                result=write_paper(idea['id'],root,provider='deepseek',formats=('latex',),diagram_engine='none')
            model.assert_not_called();self.assertEqual(result['status'],'blocked')
            self.assertEqual(result['model_calls'],[])

    def test_absence_claim_cannot_hide_as_proposal(self):
        for kind in ['proposal','literature']:
            p={'text':'The source does not explore the effect of measurement noise.','kind':kind,'source_ids':['S1'] if kind=='literature' else [],'evidence_ids':[]}
            value={'abstract':[p],'sections':[{'heading':'Limits','paragraphs':[p]}]*3}
            with self.assertRaisesRegex(ValueError,'absence of prior work'):_validate_draft(value,[{'id':'S1','access_level':'fulltext','text':'A short excerpt.'}],[])

    def test_whole_writing_route_repairs_and_resumes_materials_paper(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);idea=IdeaStore(root/'ideas.sqlite').create({'title':'Thermal conductivity study','language':'en'})
            heading_list=outline('en');calls=[];fail=True
            paragraph={'text':('We propose to inspect the thermal measurements under a declared protocol, recording assumptions and preserving uncertainty for future evaluation. '*8),
                       'kind':'proposal','source_ids':[],'evidence_ids':[]}
            def model(messages):
                nonlocal fail
                calls.append(messages)
                if 'abstract' in messages[0]['content'].lower() and 'ONE section' not in messages[0]['content']:
                    return {'abstract':[{'text':'We propose a bounded thermal-conductivity study.','kind':'proposal','source_ids':[],'evidence_ids':[]}]}
                req=next(json.loads(m['content']) for m in reversed(messages) if m['role']=='user' and m['content'].startswith('{') and 'heading' in json.loads(m['content']))
                if fail and req['heading']==heading_list[3]:return {'section':'invalid shape'}
                return {'section':{'heading':req['heading'],'paragraphs':[paragraph,paragraph,paragraph]}}
            with self.assertRaises(ValueError):write_paper(idea['id'],root,provider='offline',respond=model,formats=('latex',),compile_latex=False,diagram_engine='none',formatting_request='extended manuscript')
            self.assertEqual(len(calls),5,next(root.glob('writing-*/writing-failure.json')).read_text(encoding='utf-8'));fail=False
            result=write_paper(idea['id'],root,provider='offline',respond=model,formats=('latex',),compile_latex=False,diagram_engine='none',formatting_request='extended manuscript')
            state=json.loads((Path(result['study_dir'])/'writing-loop.json').read_text())
            self.assertEqual(state['reused_units'],3);self.assertEqual(state['fresh_calls'],6)
            manuscript=json.loads((Path(result['study_dir'])/'manuscript.json').read_text())
            self.assertNotIn('Gradient Memory',json.dumps(manuscript))
            self.assertTrue(Path(result['paths']['latex']).exists())

if __name__=='__main__':unittest.main()
