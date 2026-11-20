"""Figure schema/rendering tests. Native Office execution is verified by the demo."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import threading
from urllib.request import urlopen

from reproproof.scientific_diagrams import example,normalize,layout,create_scientific_figure
from reproproof.drawing_templates import select_slide,catalog,use_template
from reproproof.intent import _offline

class ScientificFigureTests(unittest.TestCase):
    def test_pptx_download_is_binary_with_correct_mime(self):
        from reproproof.web import WorkbenchServer
        with TemporaryDirectory() as tmp:
            out=Path(tmp);folder=out/'agent-fixture';folder.mkdir();payload=b'PK\x03\x04\xff\x00 binary transport fixture'
            (folder/'diagram.pptx').write_bytes(payload)
            server=WorkbenchServer(Path(__file__).resolve().parents[1],out,0, auth_required=False);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with urlopen('http://127.0.0.1:'+str(server.server_address[1])+'/artifacts/agent-fixture/diagram.pptx') as response:
                    self.assertEqual(response.status,200);self.assertIn('presentationml.presentation',response.headers['Content-Type']);self.assertEqual(response.read(),payload)
            finally:server.shutdown();thread.join();server.server_close()
    def test_examples_have_explicit_illustrative_scope(self):
        for kind in ['neural_network','satellite_scene']:
            s=example(kind);self.assertTrue(s['assumptions']);self.assertEqual(layout(s)['scientific_status'],'illustration_only')
            self.assertTrue(all(n['id'] in layout(s)['positions'] for n in s['nodes']))

    def test_arbitrary_code_paths_and_bad_edges_are_rejected(self):
        for change in [{'code':'print(123)'},{'asset_path':'C:/private.txt'},{'kind':[]},
                       {'edges':[{'source':'unknown','target':'stem'}]}, {'edges':[{'source':{},'target':'stem'}]}]:
            with self.subTest(change=change),TemporaryDirectory() as tmp:
                with self.assertRaises(ValueError):create_scientific_figure({**example('neural_network'),**change},tmp,['python'])
                self.assertFalse(list(Path(tmp).iterdir()))

    def test_network_backward_edges_need_a_dedicated_layout(self):
        s=example('neural_network');s['edges'].append({'source':'head','target':'input'})
        with self.assertRaises(ValueError):normalize(s)

    def test_real_python_render_produces_vector_and_raster_files(self):
        with TemporaryDirectory() as tmp:
            s=example('satellite_scene');result=create_scientific_figure(s,tmp,['python'])
            self.assertEqual(result['scientific_status'],'illustration_only')
            self.assertEqual(result['status'],'created')
            self.assertTrue(Path(result['artifacts']['png']).read_bytes().startswith(b'\x89PNG'))
            self.assertTrue(Path(result['artifacts']['pdf']).read_bytes().startswith(b'%PDF'))
            ET.fromstring(Path(result['artifacts']['svg']).read_text(encoding='utf-8'))
            self.assertEqual(json.loads((Path(result['study_dir'])/'figure-spec.json').read_text(encoding='utf-8')),s)

    def test_office_failure_is_partial_not_fake_success(self):
        with TemporaryDirectory() as tmp,patch('reproproof.scientific_diagrams.subprocess.run',side_effect=OSError('unavailable')):
            result=create_scientific_figure(example('neural_network'),tmp,['python','pptx'])
        self.assertEqual(result['status'],'partial');self.assertNotIn('pptx',result['artifacts'])
        self.assertEqual(result['backends']['pptx']['status'],'blocked')

    def test_markup_is_text_in_svg(self):
        with TemporaryDirectory() as tmp:
            s=example('neural_network');s['nodes'][0]['label']='<script>bad</script>'
            r=create_scientific_figure(s,tmp,['python']);svg=Path(r['artifacts']['svg']).read_text(encoding='utf-8')
            self.assertNotIn('<script>',svg)

    def test_registered_pptx_catalog_and_slide_selection(self):
        c=catalog();self.assertEqual(len(c['slides']),53)
        self.assertEqual(select_slide('请直接使用模板第23页'),23)
        self.assertEqual(select_slide('画Transformer结构图'),26)
        self.assertGreater(c['slides'][22]['native_shapes'],0)

    def test_template_replacements_and_unknown_slide_fail_before_office(self):
        with TemporaryDirectory() as tmp,patch('reproproof.drawing_templates.subprocess.run') as run:
            for slide,replacements in [(99,[]),(23,[{'old':'x','new':''}]),(True,[])]:
                with self.assertRaises(ValueError):use_template(slide,tmp,replacements)
            run.assert_not_called();self.assertFalse(list(Path(tmp).iterdir()))

    def test_drawing_intents_do_not_become_experiments_or_formatting(self):
        for request in ['请用PPT绘图模板画神经网络结构图','请画卫星通信场景示意图','Draw a satellite schematic in Visio']:
            self.assertEqual(_offline(request)['intent'],'figure_design')
        self.assertEqual(_offline('请根据idea撰写论文并生成图表')['intent'],'paper_writing')

    def test_model_cannot_invent_numeric_dimensions_before_mcp(self):
        from reproproof.figure_workflow import figure_task
        value=example('neural_network');value['nodes'][1]['detail']='64 channels'
        def model(messages):return copy.deepcopy(value)
        model.calls=[]
        with TemporaryDirectory() as tmp,patch('reproproof.planner.live_client',return_value=('controlled-test-double',model)),patch('reproproof.mcp_client.MCPHub.call_tool') as call:
            with self.assertRaisesRegex(ValueError,'numerical dimensions'):figure_task('请自定义画神经网络结构图，参数尚未提供。',tmp,provider='deepseek')
            call.assert_not_called()

if __name__=='__main__':unittest.main()
