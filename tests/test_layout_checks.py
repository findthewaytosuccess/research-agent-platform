"""Real OOXML/PDF parsing; simulated PDF render boundaries are explicitly patched."""
import hashlib
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zipfile

from reproproof.layout_checks import check_manuscript, _pdf_geometry, NS, W
from reproproof.manuscript_export import export_manuscript


def _pdf(path, texts):
    """Small actual PDF content streams; no renderer/font embedding is claimed."""
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer=PdfWriter()
    for text,x,y in texts:
        page=writer.add_blank_page(612,792)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
        stream=DecodedStreamObject();stream.set_data(f'BT /F1 12 Tf 1 0 0 1 {x} {y} Tm ({text}) Tj ET'.encode('ascii'))
        page[NameObject('/Contents')]=writer._add_object(stream)
    with path.open('wb') as handle:writer.write(handle)


@unittest.skipUnless(importlib.util.find_spec('docx'),'DOCX structure fixtures use bundled document runtime')
class DocxLayoutChecks(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.out=self.root/'export'
        value={'title':'研究方法与证据','language':'zh','authors':[],
               'abstract':'计划检验方法并保存独立结果。','sections':[{'heading':'方法','paragraphs':['本轮计划不替代真实结果。']}],
               'tables':[{'caption':'数据记录','headers':['方法','数值'],'rows':[['甲',1],['乙',2]],'section':'方法'}]}
        export_manuscript(value,self.out,formats=('docx','latex'),font_profile_name='simsun-three-line')
        self.word_pdf=self.root/'word.pdf';_pdf(self.word_pdf,[('Word preview test double',72,700)])
        _pdf(self.out/'manuscript.pdf',[('LaTeX render test double',72,700)])
        (self.out/'manuscript.log').write_text('Compilation completed\n',encoding='utf-8')
        info={'pages':1,'fonts':[{'name':'/ABCDEF+TimesNewRomanPSMT','embedded':True,'unicode_map':True}],
              'all_fonts_embedded':True,'extractable_cjk_characters':1}
        self.pdf_patch=patch('scripts.audit_paper_fonts.audit_pdf',return_value=info);self.pdf_patch.start();self.addCleanup(self.pdf_patch.stop)
        self.font_patch=patch('reproproof.layout_checks.font_preflight',return_value={'status':'ready','missing':[]});self.font_patch.start();self.addCleanup(self.font_patch.stop)

    def mutate(self,change):
        path=self.out/'manuscript.docx'
        with zipfile.ZipFile(path) as z:parts={name:z.read(name) for name in z.namelist()}
        tree=ET.fromstring(parts['word/document.xml']);change(tree)
        parts['word/document.xml']=ET.tostring(tree,encoding='utf-8',xml_declaration=True)
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
            for name,data in parts.items():z.writestr(name,data)

    def test_valid_structural_export_does_not_claim_autonomous_vision(self):
        path=self.out/'manuscript.docx';before=hashlib.sha256(path.read_bytes()).hexdigest()
        result=check_manuscript(self.out,self.word_pdf)
        self.assertEqual(result['status'],'passed');self.assertEqual(result['checks']['docx']['cells'],6)
        self.assertTrue(result['visual_review']['human_review_required'])
        self.assertEqual(result['visual_review']['mode'],'deterministic_geometry')
        self.assertEqual(before,hashlib.sha256(path.read_bytes()).hexdigest())

    def test_detects_real_docx_font_color_grid_and_cell_alignment_mutations(self):
        cases=[('docx_text_color',lambda t:t.find('.//w:rPr/w:color',NS).set(W+'val','0000FF')),
               ('docx_font_roles',lambda t:t.find('.//w:rPr/w:rFonts',NS).set(W+'eastAsia','Microsoft YaHei')),
               ('docx_theme_font',lambda t:t.find('.//w:rPr/w:rFonts',NS).set(W+'eastAsiaTheme','majorEastAsia')),
               ('table_background',lambda t:t.find('.//w:tc/w:tcPr/w:shd',NS).set(W+'fill','EEEEEE')),
               ('table_extra_rules',lambda t:t.find('.//w:tblPr/w:tblBorders/w:insideV',NS).set(W+'val','single')),
               ('table_vertical_alignment',lambda t:t.find('.//w:tc/w:tcPr/w:vAlign',NS).set(W+'val','bottom')),
               ('table_horizontal_alignment',lambda t:t.find('.//w:tc/w:p/w:pPr/w:jc',NS).set(W+'val','left'))]
        original=(self.out/'manuscript.docx').read_bytes()
        for code,change in cases:
            with self.subTest(code=code):
                (self.out/'manuscript.docx').write_bytes(original);self.mutate(change)
                before=(self.out/'manuscript.docx').read_bytes();result=check_manuscript(self.out,self.word_pdf)
                self.assertEqual(result['status'],'failed')
                self.assertIn(code,[f['code'] for f in result['findings']])
                self.assertIn('reexport',[a['tool'] for a in result['repair_actions']])
                self.assertEqual(before,(self.out/'manuscript.docx').read_bytes())

    def test_missing_preview_or_font_is_blocked_not_passed(self):
        result=check_manuscript(self.out)
        self.assertEqual(result['status'],'blocked');self.assertIn('word_preview_missing',[f['code'] for f in result['findings']])
        with patch('reproproof.layout_checks.font_preflight',return_value={'status':'fonts_missing','missing':['SimSun']}):
            result=check_manuscript(self.out,self.word_pdf)
        self.assertEqual(result['status'],'blocked')
        self.assertIn('fonts_missing',[f['code'] for f in result['findings']])

    def test_xcolor_substitution_is_not_a_font_warning(self):
        log=self.out/'manuscript.log';log.write_text("Package xcolor Info: Model `HTML' substituted by `rgb'.\n",encoding='utf-8')
        self.assertEqual(check_manuscript(self.out,self.word_pdf)['status'],'passed')
        log.write_text('LaTeX Font Warning: Font shape SimSun/b/n undefined\n',encoding='utf-8')
        result=check_manuscript(self.out,self.word_pdf)
        self.assertEqual(result['status'],'failed');self.assertIn('latex_font_warning',[f['code'] for f in result['findings']])

    def test_reference_only_tail_proposes_bounded_figure_fit(self):
        _pdf(self.out/'manuscript.pdf',[('Research methods and results',72,700),('References\n[1] A short bibliography entry.',72,700)])
        result=check_manuscript(self.out,self.word_pdf)
        self.assertEqual(result['status'],'failed')
        self.assertTrue(any(a['tool']=='fit_figures' and a['max_height_factor']==0.85 for a in result['repair_actions']))


@unittest.skipUnless(importlib.util.find_spec('pypdf'),'PDF checks need pypdf')
class PdfGeometryChecks(unittest.TestCase):
    def test_obvious_text_outside_page_is_reported_from_actual_pdf_content(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'outside.pdf';_pdf(path,[('Off page',-100,700)]);found=[]
            result=_pdf_geometry(path,lambda *a,**k:found.append((a,k)),'test')
            self.assertTrue(any(a[0]=='pdf_text_outside_page' for a,k in found))
            self.assertEqual(result['pages'][0]['text_origin_count'],1)

    def test_missing_artifacts_do_not_produce_false_success(self):
        with TemporaryDirectory() as tmp,patch('reproproof.layout_checks.font_preflight',return_value={'status':'ready','missing':[]}):
            result=check_manuscript(tmp)
            self.assertEqual(result['status'],'blocked')
            self.assertIn('artifact_missing',[f['code'] for f in result['findings']])

    def test_invalid_metadata_is_blocked_without_crashing(self):
        with TemporaryDirectory() as tmp,patch('reproproof.layout_checks.font_preflight',return_value={'status':'ready','missing':[]}):
            p=Path(tmp);(p/'export-manifest.json').write_text('[]');(p/'manuscript-source.json').write_text('[]')
            result=check_manuscript(p)
            self.assertEqual(result['status'],'blocked')
            self.assertIn('invalid_export_metadata',[f['code'] for f in result['findings']])


if __name__=='__main__':unittest.main()
