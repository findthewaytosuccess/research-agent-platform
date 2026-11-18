import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.ideas import IdeaStore
from reproproof.manuscript import _validate_draft, verified_evidence, write_paper


class ManuscriptTests(unittest.TestCase):
    def proposal(self):
        p={'text':'拟检验一个明确假设。','kind':'proposal','source_ids':[],'evidence_ids':[]}
        return {'abstract':[dict(p)],'sections':[{'heading':h,'paragraphs':[dict(p)]} for h in ('背景','方法','局限')]}

    def test_unverified_observations_and_invented_sources_are_rejected(self):
        for change in ({'kind':'observation'},{'kind':'literature','source_ids':['S1']},{'evidence_ids':['fake']}):
            value=self.proposal();value['abstract'][0].update(change)
            with self.assertRaises(ValueError):_validate_draft(value,[],[])
        value=self.proposal();value['abstract'][0].update(kind='observation',text='提高99%',evidence_ids=['E1'])
        with self.assertRaises(ValueError):_validate_draft(value,[],[{'id':'E1'}])

    def test_metadata_does_not_support_findings_and_absence_is_not_inferred(self):
        value=self.proposal();value['abstract'][0].update(kind='literature',source_ids=['S1'])
        with self.assertRaises(ValueError):_validate_draft(value,[{'id':'S1','access_level':'metadata'}],[])
        value['abstract'][0]['text']='文献未涉及该研究问题。'
        with self.assertRaises(ValueError):_validate_draft(value,[{'id':'S1','access_level':'fulltext'}],[])

    def test_private_idea_cannot_call_remote(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp);idea=IdeaStore(out/'ideas.sqlite').create({'title':'private idea'})
            with patch('reproproof.planner.live_client') as client:
                with self.assertRaisesRegex(ValueError,'未授权'):
                    write_paper(idea['id'],out,provider='deepseek',formats=('latex',),diagram_engine='none',compile_latex=False)
                client.assert_not_called()
            failure=json.loads(next(out.glob('writing-*/writing-failure.json')).read_text(encoding='utf-8'))
            self.assertEqual(failure['status'],'failed')
            self.assertEqual(failure['scientific_status'],'not_established')
            trace=json.loads(next(out.glob('writing-*/writing-trace.json')).read_text(encoding='utf-8'))
            self.assertEqual(trace[-1]['status'],'failed')

    def test_offline_source_export_is_real_and_does_not_invent_results(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp);idea=IdeaStore(out/'ideas.sqlite').create({'title':'待验证优化研究','research_question':'研究一个假设','hypothesis':'拟检验控制条件的影响'})
            with patch('reproproof.planner.live_client') as model:
                result=write_paper(idea['id'],out,provider='auto',formats=('latex',),diagram_engine='none',compile_latex=False)
                model.assert_not_called()
            self.assertEqual(result['provider'],'offline')
            self.assertTrue(Path(result['paths']['latex']).is_file())
            manuscript=json.loads((Path(result['study_dir'])/'manuscript.json').read_text(encoding='utf-8'))
            self.assertEqual(manuscript['authors'],[])
            self.assertEqual(manuscript['tables'],[])
            self.assertEqual(result['audit']['verified_experiment_count'],0)

    def test_arbitrary_or_handwritten_evidence_is_rejected(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'manifest.json').write_text('{}')
            with self.assertRaises(ValueError):verified_evidence(p)

    def test_missing_fonts_do_not_trigger_substituted_word_preview(self):
        import subprocess,sys
        with TemporaryDirectory() as tmp:
            out=Path(tmp);idea=IdeaStore(out/'ideas.sqlite').create({'title':'字体检查'})
            exported={'paths':{'docx':str(out/'missing-font.docx')},'compile_status':'fonts_missing','typography':{'missing':['Required font']}}
            runtime={'docx_python':sys.executable,'office_python':sys.executable,'poppler':'configured','render_docx':'configured'}
            with patch('reproproof.authoring_runtime.runtime_paths',return_value=runtime),patch('reproproof.manuscript.subprocess.run',return_value=subprocess.CompletedProcess([],0,json.dumps(exported),'')) as process:
                result=write_paper(idea['id'],out,provider='offline',formats=('docx',),diagram_engine='none')
            self.assertEqual(process.call_count,1)
            self.assertEqual(result['audit']['docx_layout_status'],'fonts_missing')
            self.assertEqual(result['audit']['typography']['missing'],['Required font'])

    def test_missing_fulltext_snapshot_is_downgraded_before_model(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp);idea=IdeaStore(out/'ideas.sqlite').create({'title':'缺少全文','citation_ids':['lib_'+'a'*24]})
            record={'title':'Source','access_level':'fulltext','abstract':'Only the abstract is available.',
                    'local_text_path':str(out/'missing.txt')}
            def observe(messages):
                source=json.loads(messages[-1]['content'])['sources'][0]
                self.assertEqual(source['access_level'],'abstract')
                self.assertEqual(source['text'],record['abstract'])
                return self.proposal()
            with patch('reproproof.library.LiteratureLibrary.get',return_value=record):
                result=write_paper(idea['id'],out,provider='offline',respond=observe,
                    formats=('latex',),diagram_engine='none',compile_latex=False)
            self.assertEqual(result['audit']['verified_experiment_count'],0)
