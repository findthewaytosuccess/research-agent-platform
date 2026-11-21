"""Real HTTP queue/upload/export tests; no research/model stub."""
import base64
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from reproproof.web import WorkbenchServer
from reproproof.paper_figures.runner import load_request

ROOT=Path(__file__).resolve().parents[1]

class PaperFigureWebTests(unittest.TestCase):
    def test_real_upload_queue_download_resume_and_missing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            server=WorkbenchServer(ROOT,Path(tmp),0, auth_required=False);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();base='http://127.0.0.1:'+str(server.server_address[1])
            def call(path,body=None):
                request=Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers={'Origin':base,'Content-Type':'application/json'})
                with urlopen(request,timeout=8) as response:return response.status,response.read()
            def post(path,body):return json.loads(call(path,body)[1])
            def wait(job):
                deadline=time.monotonic()+35
                while time.monotonic()<deadline:
                    value=post('/api/jobs/'+job['id'],None)
                    if value['status'] in {'completed','failed','cancelled'}:return value
                    time.sleep(.1)
                self.fail('HTTP figure job timed out')
            try:
                chat=post('/api/chats',{'title':'Plot test'})['id'];source=ROOT/'examples/paper_figures/statistics-test-fixture.csv'
                upload=post('/api/uploads',{'chat_id':chat,'name':'observations.csv','content':base64.b64encode(source.read_bytes()).decode()})
                req=load_request(ROOT/'examples/paper_figures/statistics-request.json');req.pop('data_path');req['panels']=req['panels'][:1];req['style'].update(font_family='DejaVu Sans',width_inches=6,height_inches=3,legend='below')
                value=wait(post('/api/figures/jobs',{'chat_id':chat,'spec':req,'upload_ids':[upload['id']]}));self.assertEqual(value['result']['status'],'completed',value)
                pdf=next(a for a in value['artifacts'] if a['name'].endswith('/figure.pdf'));code,raw=call(pdf['url']);self.assertEqual(code,200);self.assertTrue(raw.startswith(b'%PDF'))
                resumed=wait(post('/api/figures/jobs',{'chat_id':chat,'resume':value['result']['study_dir'],'patch':{'panel_id':'line','legend':'outside'}}));self.assertEqual(resumed['result']['status'],'completed',resumed)
                old_pdf=pdf['url'];self.assertNotIn(old_pdf,[r['url'] for r in resumed['artifacts']])
                missing=wait(post('/api/figures/jobs',{'chat_id':chat,'spec':{'kind':'statistical'}}));self.assertEqual(missing['result']['status'],'needs_data');self.assertFalse(any(x['name'].endswith('/figure.pdf') for x in missing['artifacts']))
                with self.assertRaises(HTTPError) as bad:call('/api/figures/jobs',{'chat_id':chat,'spec':{'kind':'statistical','image_generation':True}})
                self.assertEqual(bad.exception.code,400)
                other=post('/api/chats',{'title':'Other'})['id']
                with self.assertRaises(HTTPError) as denied:call('/api/figures/jobs',{'chat_id':other,'resume':value['result']['study_dir']})
                self.assertEqual(denied.exception.code,400)
            finally:server.shutdown();thread.join();server.server_close()

if __name__=='__main__':unittest.main()
