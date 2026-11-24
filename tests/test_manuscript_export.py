"""Exporter validation; DOCX tests run only under the configured document runtime."""
import copy
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from reproproof.manuscript_export import export_manuscript, validate_manuscript, ExportError


def manuscript():
    return {"title":"Finite horizon comparison of gradient memory", "authors":[], "language":"en",
            "abstract":"This study examines the supplied finite horizon experiment [Reddi2018].",
            "sections":[{"heading":"Methods","paragraphs":["The experiment fixes the input sequence and compares three reviewed methods."]},
                        {"heading":"Results","paragraphs":["The supplied result is limited to the declared instance [Reddi2018]."]},
                        {"heading":"Limitations","paragraphs":["The comparison does not establish performance on other datasets."]}],
            "references":[{"id":"Reddi2018","title":"On the Convergence of Adam and Beyond",
                           "authors":["Sashank J. Reddi","Satyen Kale","Sanjiv Kumar"],"year":2018,
                           "doi":None,"url":"https://arxiv.org/abs/1904.09237"}],
            "tables":[{"caption":"Provided finite horizon observations","headers":["Method","Endpoint","Average regret"],
                       "rows":[["Adam",1.0,0.67482],["AMSGrad",-0.993627,0.027355]]}],"figures":[]}


class ExportTests(unittest.TestCase):
    def test_latex_escapes_prose_and_uses_declared_references(self):
        m=manuscript();m["sections"][0]["paragraphs"].append(r"Do not run \input{private.txt}; 50% & x_y #1.")
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{"REPROPROOF_TECTONIC":""}), patch("reproproof.manuscript_export.shutil.which",return_value=None):
            result=export_manuscript(m,Path(tmp),formats=("latex",))
            text=Path(result["paths"]["latex"]).read_text(encoding="utf-8")
            self.assertIn(r"\cite{Reddi2018}",text)
            self.assertIn(r"\textbackslash{}input\{private.txt\}",text)
            self.assertIn(r"50\% \& x\_y \#1",text)
            self.assertNotIn(r"\input{private.txt}",text)
            self.assertEqual(result["compile_status"],"compiler_missing")
            self.assertFalse(result["compilation"]["attempted"])
            self.assertFalse(result["validation"]["scientific_claims_verified_by_exporter"])
            self.assertIn("@misc{Reddi2018",Path(result["paths"]["bibtex"]).read_text(encoding="utf-8"))

    def test_unknown_citation_invalid_number_and_extra_fields_are_rejected(self):
        for mutate in [lambda m:m["sections"][0]["paragraphs"].append("Unsupported [Invented2027]"),
                       lambda m:m["tables"][0]["rows"][0].__setitem__(1,float("nan")),
                       lambda m:m.update(shell="echo bad"),
                       lambda m:m["references"][0].update(url="javascript:alert(1)")]:
            m=manuscript();mutate(m)
            with TemporaryDirectory() as tmp, self.assertRaises(ExportError):
                export_manuscript(m,Path(tmp)/"out",formats=("latex",))

    def test_nonmath_equation_commands_are_not_executable(self):
        for latex in (r"\input{secret}",r"\write18{touch hacked}",r"\includegraphics{c:/private}",r"\frac{a}{b"):
            m=manuscript();m["equations"]=[{"latex":latex}]
            with self.subTest(latex=latex), self.assertRaises(ExportError):validate_manuscript(m)
        m=manuscript();m["equations"]=[{"latex":r"\frac{R(T)}{T}"}]
        with TemporaryDirectory() as tmp:
            result=export_manuscript(m,Path(tmp),formats=("latex",))
            self.assertIn(r"\frac{R(T)}{T}",Path(result["paths"]["latex"]).read_text(encoding="utf-8"))

    def test_existing_outputs_are_preserved(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp);result=export_manuscript(manuscript(),out,formats=("latex",))
            old=Path(result["paths"]["latex"]).read_bytes()
            with self.assertRaisesRegex(ExportError,"already exists"):export_manuscript(manuscript(),out,formats=("latex",))
            self.assertEqual(old,Path(result["paths"]["latex"]).read_bytes())

    @patch("reproproof.typography.font_preflight", new=lambda profile, language: {"profile": profile, "status": "ready", "missing": []})
    def test_compilation_disables_shell_and_does_not_inherit_model_credentials(self):
        import subprocess
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{"DEEPSEEK_API_KEY":"secret-sentinel","REPROPROOF_TECTONIC":""}), \
                patch("reproproof.manuscript_export.shutil.which",side_effect=lambda name:name):
            def compile_stub(command,**kwargs):
                self.assertNotIn("DEEPSEEK_API_KEY",kwargs["env"])
                if command[0]=="xelatex":self.assertIn("-no-shell-escape",command)
                (Path(kwargs["cwd"])/"manuscript.pdf").write_bytes(b"%PDF-test-only")
                return subprocess.CompletedProcess(command,0,b"test-only",b"")
            with patch("reproproof.manuscript_export.subprocess.run",side_effect=compile_stub) as runner:
                result=export_manuscript(manuscript(),Path(tmp),formats=("latex",),compile_latex=True)
                self.assertEqual(result["compile_status"],"compiled")
                self.assertEqual(runner.call_count,4)

    @patch("reproproof.typography.font_preflight", new=lambda profile, language: {"profile": profile, "status": "ready", "missing": []})
    def test_tectonic_branch_is_untrusted_bounded_and_separate_from_word_pdf(self):
        import subprocess
        with TemporaryDirectory() as tmp:
            root=Path(tmp);engine=root/"tectonic.exe";engine.write_bytes(b"test-only-not-executable")
            def compile_stub(command,**kwargs):
                self.assertTrue(engine.samefile(command[0]))
                self.assertIn("--untrusted",command)
                self.assertNotIn("-Z",command)
                self.assertEqual(kwargs["timeout"],120)
                self.assertNotIn("DEEPSEEK_API_KEY",kwargs["env"])
                (Path(kwargs["cwd"])/"manuscript.pdf").write_bytes(b"%PDF-tectonic-test-only")
                return subprocess.CompletedProcess(command,0,b"stub compilation",b"")
            with patch.dict(os.environ,{"REPROPROOF_TECTONIC":str(engine),"DEEPSEEK_API_KEY":"sentinel"}), \
                    patch("reproproof.manuscript_export.subprocess.run",side_effect=compile_stub) as runner:
                result=export_manuscript(manuscript(),root/"output",formats=("latex",),compile_latex=True)
                self.assertEqual(result["compile_status"],"compiled")
                self.assertEqual(result["compilation"]["engine"],"tectonic")
                runner.assert_called_once()
            with patch.dict(os.environ,{"REPROPROOF_TECTONIC":str(engine)}):
                other=root/"word-pdf";other.mkdir();(other/"manuscript.pdf").write_bytes(b"%PDF-existing-word-output")
                with self.assertRaisesRegex(ExportError,"without a valid LaTeX"):
                    export_manuscript(manuscript(),other,formats=("latex",),compile_latex=True)

    @unittest.skipUnless(importlib.util.find_spec("docx"),"DOCX authoring tests require the configured document runtime")
    @patch("reproproof.typography.font_preflight", new=lambda profile, language: {"profile": profile, "status": "ready", "missing": []})
    def test_docx_addition_preserves_latex_compilation_record(self):
        import subprocess
        with TemporaryDirectory() as tmp, patch.dict(os.environ,{"REPROPROOF_TECTONIC":""}), \
                patch("reproproof.manuscript_export.shutil.which",side_effect=lambda name:name):
            out=Path(tmp)
            def compile_stub(command,**kwargs):
                (Path(kwargs["cwd"])/"manuscript.pdf").write_bytes(b"%PDF-compiled-test-only")
                return subprocess.CompletedProcess(command,0,b"stub",b"")
            with patch("reproproof.manuscript_export.subprocess.run",side_effect=compile_stub):
                first=export_manuscript(manuscript(),out,formats=("latex",),compile_latex=True)
            with patch("reproproof.manuscript_export.shutil.which",return_value=None):
                second=export_manuscript(manuscript(),out,formats=("docx",))
            self.assertEqual(second["compile_status"],"compiled")
            self.assertEqual(second["compilation"],first["compilation"])
            self.assertEqual(second["paths"]["pdf"],first["paths"]["pdf"])
            self.assertTrue(Path(second["paths"]["docx"]).is_file())

    @patch("reproproof.typography.font_preflight", new=lambda profile, language: {"profile": profile, "status": "ready", "missing": []})
    def test_tectonic_timeout_is_not_a_successful_pdf(self):
        import subprocess
        with TemporaryDirectory() as tmp:
            engine=Path(tmp)/"tectonic.exe";engine.write_bytes(b"test-only")
            with patch.dict(os.environ,{"REPROPROOF_TECTONIC":str(engine)}), \
                    patch("reproproof.manuscript_export.subprocess.run",side_effect=subprocess.TimeoutExpired("tectonic",120,output=b"partial log")):
                result=export_manuscript(manuscript(),Path(tmp)/"output",formats=("latex",),compile_latex=True)
            self.assertEqual(result["compile_status"],"failed")
            self.assertNotIn("pdf",result["paths"])
            self.assertEqual((Path(tmp)/"output/latex-timeout.log").read_bytes(),b"partial log")

    def test_asset_sections_and_reference_ids_are_validated(self):
        m=manuscript();m["tables"][0]["section"]="Absent"
        with self.assertRaises(ExportError):validate_manuscript(m)
        m=manuscript();m["references"].append(copy.deepcopy(m["references"][0]))
        with self.assertRaises(ExportError):validate_manuscript(m)
        m=manuscript();m["authors"]=[""]
        with self.assertRaises(ExportError):validate_manuscript(m)

    def test_assets_follow_section_order_before_snapshot_hashing(self):
        from PIL import Image
        with TemporaryDirectory() as tmp:
            root=Path(tmp);image=root/"figure.png";Image.new("RGB",(100,100),"white").save(image)
            m=manuscript()
            m["figures"]=[{"path":str(image),"caption":"Result A","section":"Results"},
                          {"path":str(image),"caption":"Method flow","section":"Methods"},
                          {"path":str(image),"caption":"Result B","section":"Results"}]
            m["tables"]=[{"caption":"Result table","headers":["Value"],"rows":[[1]],"section":"Results"},
                         {"caption":"Method parameters","headers":["Parameter"],"rows":[[2]],"section":"Methods"}]
            m["equations"]=[{"latex":"x=2","section":"Results"},{"latex":"x=1","section":"Methods"}]
            result=export_manuscript(m,root/"out",formats=("latex",))
            source=json.loads((root/"out/manuscript-source.json").read_text(encoding="utf-8"))
            self.assertEqual([f["caption"] for f in source["figures"]],["Method flow","Result A","Result B"])
            self.assertEqual([t["caption"] for t in source["tables"]],["Method parameters","Result table"])
            self.assertEqual([e["latex"] for e in source["equations"]],["x=1","x=2"])
            text=Path(result["paths"]["latex"]).read_text(encoding="utf-8")
            self.assertLess(text.index(r"\caption{Method flow}"),text.index(r"\caption{Result A}"))
            self.assertIn("figure-01.png",text)

    def test_per_figure_height_is_bounded_and_rejects_boolean(self):
        from PIL import Image
        with TemporaryDirectory() as tmp:
            image=Path(tmp)/"figure.png";Image.new("RGB",(100,200),"white").save(image)
            for height in (True,0.5,5,float("nan"),"3.0"):
                m=manuscript();m["figures"]=[{"path":str(image),"caption":"A diagram","max_height_inches":height}]
                with self.subTest(height=height),self.assertRaises(ExportError):validate_manuscript(m)

    @unittest.skipUnless(importlib.util.find_spec("docx"),"DOCX authoring tests require the configured document runtime")
    def test_docx_letter_title_repeating_table_and_numbered_citation(self):
        with TemporaryDirectory() as tmp:
            result=export_manuscript(manuscript(),Path(tmp),formats=("docx",))
            with zipfile.ZipFile(result["paths"]["docx"]) as archive:
                xml=archive.read("word/document.xml").decode()
                styles=archive.read("word/styles.xml").decode()
            self.assertIn('w:val="Title"',xml)
            self.assertIn('w:w="12240" w:h="15840"',xml)
            self.assertIn('w:tblHeader',xml)
            self.assertIn('[1]',xml)
            self.assertTrue('SimSun' in styles)
            self.assertNotIn('E8EDF2',xml)
            self.assertTrue(result["validation"]["docx_render_required"])
            self.assertFalse(result["validation"]["layout_verified"])

    @unittest.skipUnless(importlib.util.find_spec('docx'),'requires document runtime')
    def test_theme_cannot_override_declared_script_fonts(self):
        from xml.etree import ElementTree as ET
        ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'};w='{'+ns['w']+'}'
        with TemporaryDirectory() as tmp:
            result=export_manuscript(manuscript(),Path(tmp),formats=('docx',))
            with zipfile.ZipFile(result['paths']['docx']) as z:
                for part in ('word/styles.xml','word/document.xml'):
                    tree=ET.fromstring(z.read(part))
                    for fonts in tree.findall('.//w:rFonts',ns):
                        self.assertFalse(any('theme' in key.lower() for key in fonts.attrib))
                        self.assertEqual(set(('ascii','hAnsi','eastAsia','cs'))-set(k.split('}')[1] for k in fonts.attrib),set())
                styles=ET.fromstring(z.read('word/styles.xml'))
                title=styles.find("w:style[@w:styleId='Title']/w:rPr",ns)
                self.assertEqual(title.find('w:rFonts',ns).get(w+'eastAsia'),'SimSun')
                self.assertEqual(title.find('w:rFonts',ns).get(w+'ascii'),'Times New Roman')
                self.assertEqual(title.find('w:color',ns).get(w+'val'),'000000')
                self.assertEqual(title.find('w:sz',ns).get(w+'val'),title.find('w:szCs',ns).get(w+'val'))
                caption=styles.find("w:style[@w:styleId='Caption']/w:rPr",ns)
                self.assertEqual(caption.find('w:i',ns).get(w+'val'),'0')

    @unittest.skipUnless(importlib.util.find_spec('docx'),'requires document runtime')
    def test_three_line_tables_are_white_and_centered_in_both_axes(self):
        from xml.etree import ElementTree as ET
        ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'};w='{'+ns['w']+'}'
        with TemporaryDirectory() as tmp:
            result=export_manuscript(manuscript(),Path(tmp),formats=('docx','latex'))
            with zipfile.ZipFile(result['paths']['docx']) as z:tree=ET.fromstring(z.read('word/document.xml'))
            for table in tree.findall('.//w:tbl',ns):
                borders=table.find('w:tblPr/w:tblBorders',ns)
                for edge in ('top','bottom'):
                    self.assertEqual(borders.find('w:'+edge,ns).attrib,{w+'val':'single',w+'sz':'8',w+'color':'000000'})
                for edge in ('left','right','insideH','insideV'):
                    self.assertEqual(borders.find('w:'+edge,ns).get(w+'val'),'nil')
                for index,row in enumerate(table.findall('w:tr',ns)):
                    for cell in row.findall('w:tc',ns):
                        props=cell.find('w:tcPr',ns)
                        self.assertEqual(props.find('w:shd',ns).get(w+'fill'),'FFFFFF')
                        self.assertEqual(props.find('w:vAlign',ns).get(w+'val'),'center')
                        rule=props.find('w:tcBorders/w:bottom',ns)
                        if index==0:self.assertEqual(rule.get(w+'sz'),'4')
                        else:self.assertIsNone(rule)
                        for para in cell.findall('w:p',ns):
                            self.assertEqual(para.find('w:pPr/w:jc',ns).get(w+'val'),'center')
                            self.assertEqual(para.find('w:pPr/w:spacing',ns).get(w+'after'),'0')
            tex=Path(result['paths']['latex']).read_text(encoding='utf-8')
            self.assertIn(r'>{\centering\arraybackslash}m{',tex)
            self.assertIn(r'\setlength{\heavyrulewidth}{1pt}',tex)
            self.assertNotIn(r'\hline',tex)
            self.assertNotIn(r'\rowcolor',tex)

    def test_missing_fonts_block_compilation_instead_of_silent_substitution(self):
        with TemporaryDirectory() as tmp, patch('reproproof.typography.font_preflight',return_value={'missing':['Required Font'],'profile':{},'status':'fonts_missing'}), patch('reproproof.manuscript_export.shutil.which',return_value='xelatex'),patch('reproproof.manuscript_export.subprocess.run') as run:
            result=export_manuscript(manuscript(),Path(tmp),formats=('latex',),compile_latex=True)
            self.assertEqual(result['compile_status'],'fonts_missing');run.assert_not_called()
            self.assertNotIn('pdf',result['paths'])

    def test_existing_export_rejects_mixed_font_profiles(self):
        with TemporaryDirectory() as tmp:
            export_manuscript(manuscript(),Path(tmp),formats=('latex',),font_profile_name='academic-noto')
            with self.assertRaisesRegex(ExportError,'font profile'):
                export_manuscript(manuscript(),Path(tmp),formats=('docx',),font_profile_name='windows-classic')

    @unittest.skipUnless(importlib.util.find_spec("docx"),"DOCX authoring tests require the configured document runtime")
    def test_tall_figure_is_bounded_and_caption_does_not_chain_next_section(self):
        from PIL import Image
        from docx import Document
        with TemporaryDirectory() as tmp:
            root=Path(tmp);image=root/"figure.png"
            Image.new("RGB",(1000,1600),"white").save(image)
            m=manuscript();m["figures"]=[{"path":str(image),"caption":"Provided workflow diagram"}]
            result=export_manuscript(m,root/"out",formats=("docx",))
            doc=Document(result["paths"]["docx"])
            self.assertLessEqual(doc.inline_shapes[0].height.inches,3.2)
            caption=next(p for p in doc.paragraphs if "Provided workflow diagram" in p.text)
            self.assertFalse(caption.paragraph_format.keep_with_next)
            self.assertTrue(all(p.paragraph_format.keep_with_next is False for cell in doc.tables[0].rows[-1].cells for p in cell.paragraphs))
            self.assertTrue(all(p.paragraph_format.keep_with_next is True for row in doc.tables[0].rows[:-1] for cell in row.cells for p in cell.paragraphs))

    @unittest.skipUnless(importlib.util.find_spec("docx"),"DOCX authoring tests require the configured document runtime")
    def test_docx_figure_numbers_match_visual_order_and_custom_height(self):
        from PIL import Image
        from docx import Document
        with TemporaryDirectory() as tmp:
            root=Path(tmp);image=root/"figure.png";Image.new("RGB",(1000,1600),"white").save(image)
            m=manuscript();m["figures"]=[{"path":str(image),"caption":"Result figure","section":"Results"},
                                        {"path":str(image),"caption":"Workflow figure","section":"Methods","max_height_inches":2.55}]
            result=export_manuscript(m,root/"out",formats=("docx",))
            doc=Document(result["paths"]["docx"])
            captions=[p.text for p in doc.paragraphs if p.style.name=="Caption" and p.text.startswith("Figure")]
            self.assertEqual(captions,["Figure 1  Workflow figure","Figure 2  Result figure"])
            self.assertAlmostEqual(doc.inline_shapes[0].height.inches,2.55,places=3)
            self.assertAlmostEqual(doc.inline_shapes[1].height.inches,3.15,places=3)

    @unittest.skipUnless(importlib.util.find_spec("docx"),"DOCX authoring tests require the configured document runtime")
    def test_docx_never_writes_raw_latex_equation_as_word_math(self):
        m=manuscript();m["equations"]=[{"latex":r"\frac{x}{y}"}]
        with TemporaryDirectory() as tmp, self.assertRaisesRegex(ExportError,"pre-rendered"):
            export_manuscript(m,Path(tmp),formats=("docx",))


if __name__ == "__main__": unittest.main()
