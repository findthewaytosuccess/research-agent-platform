import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from reproproof.paper_figures.contracts import FigureFailure,POLICY,digest,enforce_policy,checked_artifacts,upstream_options,check_placeholders,save
from reproproof.paper_figures.data import load_data,prepare_panels,df_former
from reproproof.paper_figures.render import render,verify,restricted_program
from reproproof.paper_figures.runner import run_figure,load_request,execute
from reproproof.paper_figures.review import validate_review,visual_review,review_outcome,caption_check,reference_style
from reproproof.paper_figures.methods import prepare_method,render_method,verify_method,validate_graph
from scripts.build_paper_figure_fixtures import build


class PaperFigureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name);build(cls.root/'fixtures')
        cls.request=load_request(cls.root/'fixtures/statistics-request.json');cls.request['style']['font_family']='DejaVu Sans'
        rows,overview=load_data(cls.request['data_path']);panels,table,pending=prepare_panels(rows,overview,cls.request)
        if pending:raise AssertionError(pending)
        cls.prepared={'panels':panels,'style':cls.request['style'],'data_kind':'test_fixture'}
        cls.rendered=cls.root/'rendered';cls.rendered.mkdir();render(cls.prepared,cls.rendered,'test')
        cls.calls=json.loads((cls.rendered/'render-calls.json').read_text());cls.artists=json.loads((cls.rendered/'artist-data.json').read_text())
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def folder(self):
        p=self.root/uuid.uuid4().hex;p.mkdir();return p
    def test_all_supported_panels_real_exports_and_raw_check(self):
        result=verify(self.prepared,self.calls,self.artists)
        self.assertEqual(result['status'],'passed',result)
        self.assertEqual(result['captured_series'],12)
        self.assertTrue((self.rendered/'figure.pdf').read_bytes().startswith(b'%PDF-'))
        manifest=json.loads((self.rendered/'render-manifest.json').read_text());self.assertTrue(manifest['all_vector']);self.assertFalse(manifest['bitmap_panels'])
        from reproproof.paper_figures.contracts import inspect_exports
        self.assertTrue(inspect_exports(self.rendered)['all_vector'])
    def test_missing_unreadable_placeholder_data(self):
        with self.assertRaises(FigureFailure):load_data(self.root/'absent.csv')
        for text in ('','TODO','x,y\n1,2,3\n'):
            p=self.folder()/'bad.csv';p.write_text(text)
            with self.assertRaises(FigureFailure):load_data(p)
    def test_df_mean_best_complete_denominators_and_missing_repeats(self):
        req=load_request(self.root/'fixtures/df-request.json');rows,overview=load_data(req['data_path']);s=df_former(rows,overview,req['statistics'],self.folder())
        i1=next(r for r in s['per_instance'] if r['instance_id']=='I1');self.assertEqual(i1['mean']['outcome'],'win');self.assertEqual(i1['best']['outcome'],'loss')
        light=next(r for r in s['mean'] if r['assembly_regime']=='Light');self.assertEqual((light['win'],light['tie'],light['loss'],light['denominator']),(1,1,1,3))
        heavy=next(r for r in s['mean'] if r['assembly_regime']=='Heavy');self.assertEqual((heavy['planned_total'],heavy['observed_instances'],heavy['denominator']),(3,2,1))
        self.assertTrue(any(r['instance_id']=='I5' and r['missing_repeats']==1 for r in s['missing_repeats']))
    def test_duplicate_repeat_is_rejected(self):
        req=load_request(self.root/'fixtures/df-request.json');rows,overview=load_data(req['data_path'])
        with self.assertRaises(FigureFailure):df_former(rows+[rows[0]],overview,req['statistics'],self.folder())
    def test_single_run_cannot_get_seed_error_and_no_partial_table_leak(self):
        rows,ov=load_data(self.request['data_path']);rows=[r for r in rows if r['seed']=='0']
        spec=copy.deepcopy(self.request);spec['panels']=[spec['panels'][-1]]
        panels,table,pending=prepare_panels(rows,ov,spec);self.assertFalse(panels);self.assertFalse(table);self.assertEqual(pending[0]['status'],'needs_repeats')
    def test_explicit_units_tolerance_and_filters(self):
        rows,ov=load_data(self.request['data_path']);spec=copy.deepcopy(self.request);spec['panels']=spec['panels'][:1]
        spec['panels'][0].pop('tolerance');self.assertTrue(prepare_panels(rows,ov,spec)[2])
        spec['panels'][0]['tolerance']={'atol':0,'rtol':0};spec['panels'][0]['filter']={'algorithm':'A'}
        p,t,missing=prepare_panels(rows,ov,spec);self.assertFalse(missing);self.assertEqual(len(p[0]['series']),1);self.assertEqual(len(t),3)
    def test_exact_scale10_label_swap_and_panel_swap(self):
        for attack in ('scale10','swap_labels','swap_panels'):
            calls=copy.deepcopy(self.calls);artists=copy.deepcopy(self.artists)
            for r in artists['series']:
                if attack=='scale10':r['y']=[10*y for y in r['y']]
                if attack=='swap_labels':r['label']='B' if r['label']=='A' else 'A'
                if attack=='swap_panels':r['panel_id']='scatter' if r['panel_id']=='line' else 'line' if r['panel_id']=='scatter' else r['panel_id']
            self.assertEqual(verify(self.prepared,calls,artists)['status'],'failed',attack)
    def test_real_wrong_draws_are_rejected_and_outcome_colors_distinct(self):
        from reproproof.paper_figures.render import algorithm_style,style_config
        style=style_config({'font_family':'DejaVu Sans'})
        self.assertEqual(len({algorithm_style(k,style)['color'] for k in ('win','tie','loss')}),3)
        prepared=copy.deepcopy(self.prepared);prepared['panels']=prepared['panels'][:2];prepared['style'].update(width_inches=6,height_inches=3)
        for fault in ('scale10','swap_labels','swap_panels'):
            out=self.folder();render(prepared,out,fault,fault=fault)
            calls=json.loads((out/'render-calls.json').read_text(encoding='utf-8'));artists=json.loads((out/'artist-data.json').read_text(encoding='utf-8'))
            self.assertEqual(verify(prepared,calls,artists)['status'],'failed',fault)
    def test_empty_capture_unknown_artist_and_out_of_range(self):
        self.assertEqual(verify(self.prepared,[],{})['status'],'failed')
        a=copy.deepcopy(self.artists);a['unknown_artists']=[{'type':'Unknown'}];self.assertEqual(verify(self.prepared,self.calls,a)['status'],'failed')
        a=copy.deepcopy(self.artists);a['axes'][0]['ylim']=[0,1];self.assertEqual(verify(self.prepared,self.calls,a)['status'],'failed')
    def test_critic_missing_fields_parse_timeout_and_critical_survive(self):
        for value in ({},{'issues':[]},{'status':'passed','issues':[{}]}):
            with self.assertRaises(FigureFailure):validate_review(value,{'x'})
        for responder in (lambda _: {},lambda _:(_ for _ in ()).throw(TimeoutError('fixture timeout'))):
            r=visual_review(self.rendered/'figure.png',{},['x'],{'status':'passed'},respond=responder);self.assertEqual(r['status'],'review_error');self.assertIsNone(r['issues'])
        issue={'element_id':'x','severity':'critical','message':'overlap','rule':'overlap','patch':{}}
        result=review_outcome([{'status':'needs_revision','issues':[issue]}]*2,1);self.assertEqual(result['status'],'repair_exhausted');self.assertEqual(result['issues'][0]['severity'],'critical')
    def test_caption_mean_best_and_body_mismatch(self):
        for req in ({'df_rule':'mean','caption':{'aggregation':'best'}},{'df_rule':'mean','body_reference':'best run wins'},{'df_rule':'best','caption':'baseline mean wins'}):self.assertEqual(caption_check(req,[],{'verified':True})['status'],'failed')
    def test_policy_defaults_credentials_and_optional_adapters(self):
        with patch.dict(os.environ,{'GOOGLE_API_KEY':'not-a-real-key','OPENAI_API_KEY':'not-a-real-key'}):self.assertFalse(enforce_policy({})['image_generation'])
        for req in ({'image_generation':True},{'enhance':'auto'},{'renderer':'imagegen'}):
            with self.assertRaises(FigureFailure):enforce_policy(req)
        self.assertIn('--skip-enhance',upstream_options('AutoIllustrate',self.root)['arguments']);self.assertEqual(upstream_options('PaperVizAgent',self.root)['task_name'],'plot')
    def test_old_artifact_never_promoted_and_placeholder_types(self):
        p=self.folder();(p/'figure.png').write_bytes(b'old');save(p/'render-manifest.json',{'run_id':'old','policy':POLICY,'files':{'figure.png':digest(p/'figure.png')}})
        with self.assertRaises(FigureFailure):checked_artifacts(p,['figure.png'],'new')
        (p/'placeholders_1.jsonl').write_text('{"status":"pending"}\n');self.assertEqual(check_placeholders(p)['status'],'failed')
        (p/'placeholders_1.jsonl').write_text('{"status":"completed","renderer":"svg"}\n');(p/'placeholders_1_mpl.jsonl').write_text('{"path":"figure.png"}\n');self.assertEqual(check_placeholders(p)['status'],'passed')
    def test_generated_program_cannot_run_arbitrary_python(self):
        for code in ('import os','while True: pass','__import__("os")','emit("a","b");open("x")'):
            with self.assertRaises(FigureFailure):restricted_program(code,lambda *a:None)
        seen=[];restricted_program('emit("a","b")',lambda *a:seen.append(a));self.assertEqual(seen,[('a','b')])
    def test_method_sources_local_alias_and_misconnected_arrow(self):
        req=load_request(self.root/'fixtures/method-request.json');req['style']['font_family']='DejaVu Sans';p=self.folder();prepared=prepare_method(req,p);render_method(prepared,p,'method')
        actual=json.loads((p/'method-artists.json').read_text());self.assertEqual(verify_method(prepared,actual,p/'figure.svg')['status'],'passed')
        actual['edges'][0]['start'],actual['edges'][0]['end']=actual['edges'][0]['end'],actual['edges'][0]['start'];self.assertEqual(verify_method(prepared,actual,p/'figure.svg')['status'],'failed')
        req['method_patch']=[{'node_id':'stats','display_label':'Statistics'}];edited=prepare_method(req,self.folder());self.assertEqual(edited['graph']['edges'],prepared['graph']['edges']);self.assertEqual(edited['graph']['nodes'][1]['id'],'stats')
        bad=copy.deepcopy(prepared['graph']);bad['edges'][0]['to']='input.wrong'
        with self.assertRaises(FigureFailure):validate_graph(bad,prepared['source_blocks'])
    def test_reference_style_does_not_infer_values(self):
        style=reference_style(self.rendered/'figure.png',['A','B']);self.assertFalse(style['numerical_values_extracted']);self.assertEqual(len(style['sha256']),64)
    def test_utf8_runner_and_empty_program_not_published(self):
        spec=copy.deepcopy(self.request);spec['panels']=spec['panels'][:1];spec['panels'][0]['title']='Measured trend — UTF-8';spec['custom_program']=''
        result=run_figure(spec,self.folder());self.assertEqual(result['status'],'validation_failed',result);self.assertNotIn('pdf',result['artifacts']);self.assertFalse((Path(result['study_dir'])/'published.json').exists())
    def test_actual_mcp_nested_worker(self):
        import asyncio,importlib.util
        if importlib.util.find_spec('mcp') is None:self.skipTest('optional MCP SDK unavailable')
        from reproproof.mcp_client import MCPHub,write_config
        from reproproof.paper_figures.runner import ROOT
        out=self.folder();request=load_request(ROOT/'examples/paper_figures/method-request.json');request['style']['font_family']='DejaVu Sans';request['timeout_seconds']=20
        config={'version':1,'servers':{'figure':{'transport':'stdio','enabled':True,'command':'{python}','args':['-m','reproproof.mcp_figure_server','--out',str(out)],'cwd':'{root}',
            'env':{k:k for k in ('WINDIR','COMSPEC','TMP') if os.environ.get(k)},'allowed_tools':['render_paper_figure'],'auto_tools':['render_paper_figure'],'timeout_seconds':45}}}
        write_config(out/'mcp.json',config,ROOT);reply=asyncio.run(MCPHub(out/'mcp.json',ROOT).call_tool('figure','render_paper_figure',{'request':request},automatic=True))
        result=reply.get('structuredContent') or json.loads(reply['content'][0]['text']);self.assertEqual(result['status'],'completed',result)
        folder=Path(result['artifacts']['pdf']).parent;env=json.loads((folder/'render-environment.json').read_text(encoding='utf-8'));self.assertEqual(env['thread_limit'],1);self.assertFalse(env['credentials_inherited'])
    def test_runner_resume_cache_hash_and_local_patch(self):
        spec=copy.deepcopy(self.request);spec['panels']=spec['panels'][:1];spec['style'].update(width_inches=6,height_inches=3);out=self.folder()
        source=out/'input.csv';original=Path(spec['data_path']).read_bytes();source.write_bytes(original);spec['data_path']=str(source)
        first=run_figure(spec,out);self.assertEqual(first['status'],'completed',first)
        resumed=run_figure(None,out,resume=first['study_dir']);self.assertTrue(resumed['cache_hit'])
        edited=run_figure(None,out,resume=first['study_dir'],patch={'panel_id':'line','legend':'outside'});self.assertEqual(edited['status'],'completed',edited);self.assertEqual(digest(first['artifacts']['data']),digest(edited['artifacts']['data']))
        source.write_bytes(original+b'\n');blocked=run_figure(None,out,resume=first['study_dir'],patch={'legend':'below'});self.assertEqual(blocked['status'],'input_changed');source.write_bytes(original)
        Path(edited['artifacts']['png']).write_bytes(b'old enhanced');fixed=run_figure(None,out,resume=first['study_dir']);self.assertFalse(fixed.get('cache_hit'));self.assertEqual(fixed['status'],'completed',fixed)
    def test_busy_resume_preserves_cancel_and_independent_tasks_cancel(self):
        task=self.folder()/'paper-figure-busy';task.mkdir();save(task/'request.json',self.request);(task/'task.lock').write_text(str(os.getpid()));(task/'cancel.request').write_text('cancel')
        self.assertEqual(run_figure(None,task.parent,resume=task)['status'],'busy');self.assertTrue((task/'cancel.request').exists())
        a=self.folder();b=self.folder();cancel=threading.Event();result={}
        def worker(folder,event,label):
            try:execute([sys.executable,'-c','import time;time.sleep(1.0)'],folder,folder,label,4,event);result[label]='completed'
            except FigureFailure as exc:result[label]=exc.status
        t1=threading.Thread(target=worker,args=(a,cancel,'a'));t2=threading.Thread(target=worker,args=(b,None,'b'));t1.start();t2.start();time.sleep(.15);cancel.set();t1.join();t2.join();self.assertEqual(result,{'a':'cancelled','b':'completed'})
        with self.assertRaises(FigureFailure) as raised:execute([sys.executable,'-c','import time;time.sleep(4)'],a,a,'timeout',1)
        self.assertEqual(raised.exception.status,'timeout')

if __name__=='__main__':unittest.main()
