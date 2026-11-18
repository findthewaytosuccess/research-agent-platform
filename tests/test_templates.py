"""Template data integrity, isolation and content-mapping regressions.

Compiler/Word execution is covered separately by scripts/demo_templates.py.
"""
import copy
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile
from xml.etree import ElementTree as ET

from reproproof.template_registry import IDS,get_template,list_templates,select_template,unpack_original
from reproproof.template_export import export_template
from reproproof.formatting_agent import format_manuscript
from reproproof.web import template_options
from scripts.demo_templates import SAMPLE


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def test_registry_originals_are_verified_and_have_native_formats(self):
        self.assertEqual(len(list_templates()),10)
        for name in IDS:self.assertTrue(get_template(name)['asset_sha256'])
        self.assertEqual(get_template('ieee-pes-word')['supported_formats'],['docx'])
        self.assertEqual(get_template('acl-2026')['supported_formats'],['latex'])

    def test_unknown_version_and_conflicting_selection_rejected(self):
        for request in ['换成ACL 2027模板','使用ACL和CVPR模板']:
            with self.assertRaises(ValueError):select_template(request)
        with self.assertRaises(ValueError):select_template('用ACL模板','ieee-transactions')
        self.assertEqual(select_template('切换到ACL匿名模板','ieee-transactions'),'acl-2026')
        with self.assertRaises(ValueError):get_template('../catalog.json')

    def test_tampered_catalog_rejected(self):
        from reproproof import template_registry
        with patch.object(template_registry,'digest',return_value='bad'):
            with self.assertRaises(ValueError):get_template('acl-2026')

    def test_zip_path_escape_rejected(self):
        archive=self.root/'bad.zip'
        with zipfile.ZipFile(archive,'w') as z:z.writestr('../escape','bad')
        with self.assertRaises(ValueError):unpack_original({'asset_path':str(archive)},self.root/'out')
        self.assertFalse((self.root/'escape').exists())

    def test_switch_keeps_source_and_anonymizes_only_presentation(self):
        a=export_template(SAMPLE,self.root/'ieee','ieee-transactions',compile_pdf=False)
        b=export_template(SAMPLE,self.root/'acl','acl-2026',compile_pdf=False)
        self.assertEqual(a['source_sha256'],b['source_sha256'])
        final=Path(a['paths']['latex']).read_text(encoding='utf-8')
        anon=Path(b['paths']['latex']).read_text(encoding='utf-8')
        self.assertIn('Synthetic Test Author',final);self.assertNotIn('Synthetic Test Author',anon)
        for sentinel in ['2/3','1/3','E1','M0','J0O1','J1O2','[21, 22]']:
            self.assertIn(sentinel,final);self.assertIn(sentinel,anon)
        self.assertIn('Synthetic Test Author',(self.root/'acl/manuscript-source.json').read_text())

    def test_template_branch_does_not_invoke_generic_typography(self):
        with patch('reproproof.template_workflow.run_template_task',return_value={'status':'completed'}) as run:
            with patch('reproproof.skill_runtime.plan_typography',side_effect=AssertionError('generic style override')):
                result=format_manuscript('换成ACL模板','source',self.root)
        self.assertEqual(result['status'],'completed');self.assertEqual(run.call_args.kwargs['template_id'],'acl-2026')

    def test_request_options_are_bounded(self):
        for value in [{'template_id':'../evil'},{'template_stage':'accepted'},{'submission_id':r'\input{x}'}]:
            with self.assertRaises(ValueError):template_options(value)
        self.assertEqual(template_options({'template_id':'acl-2026'})['template_stage'],'default')

    def test_word_count_is_not_word_format(self):
        self.assertEqual(select_template('Use the IEEE Transactions template with 3500 words.','ieee-transactions'),'ieee-transactions')
        self.assertEqual(select_template('使用 IEEE Word模板'),'ieee-pes-word')

    def test_rendered_evidence_loss_is_detected_independently(self):
        from reproproof.template_workflow import rendered_markers
        result=rendered_markers(SAMPLE,'2/3 1/3 E1 M0 [21, 22]')
        self.assertEqual(result['missing'],[])
        result=rendered_markers(SAMPLE,'2/3 1/3 M0 [21, 22]')
        self.assertEqual(result['missing'],['E1'])

    def test_chat_keeps_writing_verdict_when_template_result_is_nested(self):
        from reproproof.web import chat_answer
        verdict='实验证据 E1：排程不可行，M0 [21, 22]。'
        result={'idea_id':'fixture','answer':verdict,'formatting':{'template_id':'acl-2026','answer':'模板生成完成。'}}
        self.assertEqual(chat_answer(result,self.root,''),verdict)

    @unittest.skipUnless(importlib.util.find_spec('docx'),'requires configured document runtime')
    def test_word_preserves_original_styles_and_removes_sample_notes(self):
        result=export_template(SAMPLE,self.root/'word','ieee-pes-word',compile_pdf=False)
        self.assertTrue(result['template']['styles_preserved']);self.assertTrue(result['template']['numbering_preserved'])
        with zipfile.ZipFile(result['paths']['docx']) as z:
            root=ET.fromstring(z.read('word/document.xml'));ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
            self.assertEqual(root.find('.//w:sectPr/w:cols',ns).get('{'+ns['w']+'}num'),'2')
            for part in ['word/footnotes.xml','word/endnotes.xml']:
                if part in z.namelist():
                    self.assertFalse(ET.fromstring(z.read(part)).findall('.//w:t',ns))
            self.assertIn(b'Synthetic Test Author',z.read('word/document.xml'))


if __name__=='__main__':unittest.main()
