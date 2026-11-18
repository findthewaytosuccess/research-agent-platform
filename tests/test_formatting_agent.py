"""Control-flow tests: real source/skill resolution, explicit tool-boundary spies."""
from contextlib import ExitStack
import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.formatting_agent import format_manuscript
from reproproof.manuscript_sources import resolve_manuscript
from reproproof.manuscript_export import validate_manuscript
from reproproof.typography import font_profile


def dump(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


class FormattingAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'writing-source';self.source.mkdir()
        self.m={'title':'Frozen experiment manuscript','authors':[],'language':'en','abstract':'A bounded research proposal.',
                'sections':[{'heading':'Methods','paragraphs':['The experiment is still planned.']}],
                'tables':[],'figures':[],'references':[]}
        dump(self.source/'manuscript.json',self.m);dump(self.source/'writing-result.json',{'private_input':True})
        self.calls=[];self.exports=[]

    def existing(self,manuscript=None):
        folder=self.source/'exports';folder.mkdir(exist_ok=True)
        m=validate_manuscript(manuscript or self.m)
        dump(folder/'manuscript-source.json',m)
        paths={k:str(folder/n) for k,n in [('docx','manuscript.docx'),('latex','manuscript.tex'),('pdf','manuscript.pdf')]}
        for path in paths.values():Path(path).write_bytes(b'controlled test fixture, not a real document')
        dump(folder/'export-manifest.json',{'paths':paths,'compile_status':'compiled','typography':{'profile':font_profile('simsun-three-line')}})
        return folder

    def call_stub(self,command,log_dir,label,timeout=160):
        self.calls.append(label)
        if label=='export':
            start=command.index('--formats')+1;formats=[]
            for arg in command[start:]:
                if arg.startswith('--'):break
                formats.append(arg)
            self.exports.append(formats)
            folder=Path(command[command.index('--out')+1]);folder.mkdir(parents=True)
            paths={}
            for key,name in [('docx','manuscript.docx'),('latex','manuscript.tex')]:
                if key in formats:
                    target=folder/name;target.write_bytes(b'explicit export tool test double');paths[key]=str(target)
            if 'latex' in formats:
                pdf=folder/'manuscript.pdf';pdf.write_bytes(b'%PDF-test-only');paths['pdf']=str(pdf)
            result={'paths':paths,'compile_status':'compiled' if 'latex' in formats else 'not_requested'}
            dump(folder/'manuscript-source.json',validate_manuscript(json.loads(Path(command[command.index('--input')+1]).read_text(encoding='utf-8'))))
            dump(folder/'export-manifest.json',result)
            return subprocess.CompletedProcess(command,0,json.dumps(result),'')
        if label=='render':
            folder=Path(command[command.index('--out')+1]);folder.mkdir(parents=True)
            (folder/'manuscript.pdf').write_bytes(b'%PDF-render-test-only')
        return subprocess.CompletedProcess(command,0,'{}','')

    def boundaries(self,check=None,runtime=None):
        stack=ExitStack();self.addCleanup(stack.close)
        runtime=runtime or {k:sys.executable for k in ('docx_python','render_docx','office_python','poppler')}
        stack.enter_context(patch('reproproof.authoring_runtime.runtime_paths',return_value=runtime))
        stack.enter_context(patch('reproproof.typography.font_preflight',return_value={'status':'ready','missing':[]}))
        stack.enter_context(patch('reproproof.formatting_agent._call',side_effect=self.call_stub))
        checker=stack.enter_context(patch('reproproof.formatting_agent._check',side_effect=check or (lambda *a,**k:{'status':'passed','findings':[],'repair_actions':[]})))
        figures=stack.enter_context(patch('reproproof.formatting_agent._figures',return_value=[]))
        return checker,figures

    def test_private_remote_denied_before_skill_or_model_and_auto_is_offline(self):
        with patch('reproproof.skill_runtime.plan_typography') as plan:
            with self.assertRaisesRegex(ValueError,'未授权'):
                format_manuscript('排版',self.source,self.root,provider='deepseek')
            plan.assert_not_called()
        self.boundaries()
        with patch('reproproof.planner.live_client') as model:
            result=format_manuscript('请按默认规范排版',self.source,self.root,provider='auto')
            model.assert_not_called()
        self.assertEqual(result['provider'],'offline')
        self.assertTrue(result['private_input'])

    def test_unsupported_request_never_invokes_export_tools(self):
        self.boundaries()
        result=format_manuscript('请把标题改成红色',self.source,self.root)
        self.assertEqual(result['status'],'needs_clarification')
        self.assertEqual(self.calls,[])

    def test_repair_budget_is_bounded_and_source_is_preserved(self):
        failed={'status':'failed','findings':[{'code':'table_background'}],
                'repair_actions':[{'tool':'reexport'}]}
        self.boundaries(check=lambda *a,**k:copy.deepcopy(failed))
        before=(self.source/'manuscript.json').read_bytes()
        result=format_manuscript('按默认规范排版',self.source,self.root,max_repairs=2)
        self.assertEqual(result['status'],'needs_review')
        self.assertEqual(len(self.exports),3)
        self.assertEqual((self.source/'manuscript.json').read_bytes(),before)
        with self.assertRaises(ValueError):format_manuscript('排版',self.source,self.root,max_repairs=3)

    def test_blocked_old_preview_can_be_rebuilt_from_valid_structured_source(self):
        self.existing();sequence=iter([{'status':'blocked','findings':[{'code':'word_preview_missing'}]},
                                      {'status':'passed','findings':[],'repair_actions':[]}])
        self.boundaries(check=lambda *a,**k:next(sequence))
        result=format_manuscript('按默认规范排版',self.source,self.root,max_repairs=0)
        self.assertEqual(result['status'],'completed');self.assertEqual(len(self.exports),1)

    def test_stale_existing_export_cannot_replace_current_scientific_text(self):
        old=copy.deepcopy(self.m);old['sections'][0]['paragraphs']=['A superseded draft with different scientific meaning.']
        self.existing(old);self.boundaries()
        result=format_manuscript('按默认规范排版',self.source,self.root)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(len(self.exports),1,'A passed layout check does not prove the existing PDF matches current manuscript content')

    def test_figure_letters_are_not_assumed_correct_by_pdf_body_font_checks(self):
        image=self.source/'figure.png';image.write_bytes(b'\x89PNG\r\n\x1a\nfixture')
        self.m['figures']=[{'path':str(image),'caption':'Source figure','section':'Methods'}]
        dump(self.source/'manuscript.json',self.m);self.existing()
        _,figures=self.boundaries()
        result=format_manuscript('中文宋体，英文 Times New Roman，全部图中文字也统一',self.source,self.root)
        self.assertEqual(result['status'],'completed')
        figures.assert_called_once()

    def test_requested_word_only_does_not_require_latex_pdf(self):
        self.boundaries();result=format_manuscript('仅生成 Word，按默认规范排版',self.source,self.root)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(self.exports,[['docx']])
        self.assertEqual(set(result['paths']),{'docx'})

    def test_requested_pdf_only_does_not_require_word_render_service(self):
        self.boundaries(runtime={'docx_python':sys.executable})
        result=format_manuscript('仅生成 PDF，按默认规范排版',self.source,self.root)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(self.exports,[['latex']]);self.assertNotIn('render',self.calls)
        self.assertNotIn('docx',result['paths'])

    def test_bad_source_or_image_cannot_escape_catalog(self):
        with TemporaryDirectory() as outside:
            p=Path(outside)/'manuscript.json';dump(p,self.m)
            with self.assertRaises(ValueError):resolve_manuscript(p.parent,self.root)
            image=Path(outside)/'image.png';image.write_bytes(b'\x89PNG\r\n\x1a\nfixture')
            self.m['figures']=[{'path':str(image),'caption':'outside'}]
            dump(self.source/'manuscript.json',self.m)
            with self.assertRaises(ValueError):resolve_manuscript(self.source,self.root)

    def test_local_vision_can_trigger_one_bounded_reexport(self):
        self.boundaries()
        failed={'status':'failed','all_pages_reviewed':True,'findings':[{'code':'font_mismatch','message':'字体不符'}],
                'repair_actions':[{'tool':'reexport'}]}
        passed={'status':'passed','all_pages_reviewed':True,'findings':[],'repair_actions':[]}
        with patch('reproproof.vision_review.vision_configuration',return_value={'available':True}),patch('reproproof.vision_review.review_pages',side_effect=[failed,passed]) as vision:
            result=format_manuscript('只输出Word，按默认规范排版',self.source,self.root)
        self.assertEqual(result['status'],'completed');self.assertTrue(result['automatic_visual_review'])
        self.assertEqual(vision.call_count,2);self.assertEqual(len(self.exports),2)

    def test_unavailable_configured_vision_is_not_a_visual_pass(self):
        self.boundaries()
        with patch('reproproof.vision_review.vision_configuration',return_value={'available':True}),patch('reproproof.vision_review.review_pages',return_value={'status':'unavailable','all_pages_reviewed':False}):
            result=format_manuscript('只输出Word，按默认规范排版',self.source,self.root)
        self.assertEqual(result['status'],'needs_review');self.assertFalse(result['automatic_visual_review'])

    def test_preview_must_match_docx_and_pdf_hashes(self):
        import hashlib
        from reproproof.formatting_agent import _preview_for
        exports=self.existing();preview=self.source/'layout-review';preview.mkdir()
        pdf=preview/'manuscript.pdf';pdf.write_bytes(b'old preview')
        self.assertIsNone(_preview_for(exports))
        dump(preview/'render-manifest.json',{'input_docx_sha256':hashlib.sha256((exports/'manuscript.docx').read_bytes()).hexdigest(),
            'output_pdf_sha256':hashlib.sha256(pdf.read_bytes()).hexdigest()})
        self.assertEqual(_preview_for(exports),pdf)
        (exports/'manuscript.docx').write_bytes(b'new document')
        self.assertIsNone(_preview_for(exports))


if __name__=='__main__':unittest.main()
