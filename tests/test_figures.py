"""Actual scientific plotting/SVG tests; native Visio is separately smoke-tested."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import subprocess

from reproproof.figures import create_plot, create_diagram, normalize_plot, normalize_diagram, diagram_layout, FigureError


class FigureTests(unittest.TestCase):
    def plot(self):
        return {"kind":"line","title":"Measured observations","x_label":"Step","y_label":"Error",
                "series":[{"label":"method","x":[1,2,3],"y":[.5,.25,.125],"y_error":[.01,.01,.02]}],
                "x_tick_labels":["early","middle","late"],
                "source_note":"Explicit synthetic protocol fixture, not an experiment claim."}

    def test_real_matplotlib_exports_and_preserves_exact_values(self):
        with TemporaryDirectory() as tmp:
            result=create_plot(self.plot(),Path(tmp))
            paths={k:Path(v) for k,v in result["artifacts"].items()}
            self.assertEqual(result["status"],"created")
            self.assertEqual(result["engine"],"matplotlib")
            self.assertTrue(paths["png"].read_bytes().startswith(b"\x89PNG"))
            self.assertTrue(paths["pdf"].read_bytes().startswith(b"%PDF"))
            self.assertIn("<svg",paths["svg"].read_text(encoding="utf-8"))
            recorded=json.loads(paths["spec"].read_text(encoding="utf-8"))
            self.assertEqual(recorded["series"],self.plot()["series"])
            self.assertEqual(recorded["scientific_status"],"not_independently_verified")
            for font in recorded['typography']['fonts'].values():
                self.assertTrue(Path(font['path']).is_file())
                self.assertEqual(len(font['sha256']),64)
            self.assertEqual(recorded['typography']['svg_text'],'glyph_paths')

    def test_csv_selection_is_explicit_numeric_and_bounded(self):
        with TemporaryDirectory() as tmp:
            source=Path(tmp)/"observations.csv"
            source.write_text("step,error\n1,0.5\n2,0.25\n",encoding="utf-8")
            value=normalize_plot({"csv_path":str(source),"x_column":"step","y_column":"error"})
            self.assertEqual(value["series"][0]["y"],[.5,.25])
            self.assertEqual(len(value["source"]["sha256"]),64)
            source.write_text("step,error\n1,not-a-number\n",encoding="utf-8")
            with self.assertRaises(FigureError):
                normalize_plot({"csv_path":str(source),"x_column":"step","y_column":"error"})

    def test_invalid_data_never_creates_an_output(self):
        for patch in [{"series":[{"x":[1],"y":[True]}]}, {"series":[{"x":[1],"y":[float("nan")]}]},
                      {"series":[{"x":[1,2],"y":[3]}]}, {"kind":"python"}, {"code":"exec('x')"},
                      {"series":[{"x":[1],"y":[3],"y_error":[-1]}]}, {"x_tick_labels":["only one"]}]:
            with TemporaryDirectory() as tmp,self.subTest(patch=patch):
                with self.assertRaises(FigureError):
                    create_plot({**self.plot(),**patch},Path(tmp))
                self.assertEqual(list(Path(tmp).iterdir()),[])

    def test_svg_diagram_is_escaped_and_preserves_long_labels(self):
        label="<script>alert(1)</script> " + "研究步骤"*15
        spec={"title":"Draft <flow>","nodes":[{"id":"a","label":label},{"id":"b","label":"Evidence review"}],
              "edges":[{"source":"a","target":"b","label":"next"}]}
        with TemporaryDirectory() as tmp:
            result=create_diagram(spec,Path(tmp))
            svg=Path(result["artifacts"]["svg"]).read_text(encoding="utf-8")
            self.assertNotIn("<script>",svg)
            from xml.etree import ElementTree as ET
            from reproproof.typography import font_profile
            title=ET.fromstring(svg).find('{http://www.w3.org/2000/svg}text')
            self.assertEqual(title.attrib['fill'],'#000000')
            profile=font_profile()
            self.assertTrue(title.attrib['font-family'].startswith(profile['heading_latin']+','+profile['heading_cjk']))
            saved=json.loads(Path(result["artifacts"]["spec"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["spec"]["nodes"][0]["label"],label)
            self.assertEqual("".join(saved["layout"]["positions"]["a"]["text_lines"]).replace(" ",""),label.replace(" ",""))

    def test_diagram_rejects_commands_unknown_edges_and_duplicate_ids(self):
        for spec in [
            {"nodes":[{"id":"a","label":"A"}],"command":"shell"},
            {"nodes":[{"id":"a","label":"A"}],"edges":[{"source":"a","target":"missing"}]},
            {"nodes":[{"id":"a","label":"A"},{"id":"a","label":"duplicate"}]},
            {"nodes":[{"id":"../bad","label":"A"}]},
        ]:
            with self.subTest(spec=spec),self.assertRaises(FigureError):
                normalize_diagram(spec)

    def test_print_layout_keeps_labels_readable_after_word_scaling(self):
        labels=["文献证据与可检验假设", "W"*40, "Experiment plan", "Method execution", "独立结果核验", "作者审阅与定稿"]
        spec=normalize_diagram({"nodes":[{"id":str(i),"label":label} for i,label in enumerate(labels)],"edges":[]})
        layout=diagram_layout(spec)
        self.assertEqual(layout["width"],8.25)
        for p in layout["positions"].values():
            self.assertEqual(p["font_points"],16)
            self.assertGreaterEqual(p["line_pitch"],.28)
            self.assertGreaterEqual(p["height"],len(p["text_lines"])*.30+.25)
            self.assertGreaterEqual(p["font_points"]*6.5/layout["width"],12)
        self.assertTrue(all(len(line)<=8 for line in layout["positions"]["0"]["text_lines"]))
        self.assertTrue(all(len(line)<=8 for line in layout["positions"]["1"]["text_lines"]))

    def test_each_run_uses_a_new_directory_without_overwriting(self):
        spec={"nodes":[{"id":"a","label":"Idea"}],"edges":[]}
        with TemporaryDirectory() as tmp:
            a=create_diagram(spec,Path(tmp));b=create_diagram(spec,Path(tmp))
            self.assertNotEqual(a["run_dir"],b["run_dir"])
            self.assertTrue(Path(a["artifacts"]["svg"]).is_file())

    def test_native_failure_is_not_mislabelled_as_svg_success(self):
        spec={"nodes":[{"id":"a","label":"Idea"}],"edges":[]}
        with TemporaryDirectory() as tmp, patch("reproproof.figures.subprocess.run",return_value=subprocess.CompletedProcess([],2,b"",b"unavailable")):
            result=create_diagram(spec,Path(tmp),"visio")
            self.assertEqual(result["status"],"blocked")
            self.assertEqual(result["engine"],"visio")
            self.assertNotIn("vsdx",result["artifacts"])
            self.assertNotIn("svg",result["artifacts"])


if __name__=="__main__":
    unittest.main()
