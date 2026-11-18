"""Only local HTTP protocol simulations; no real vision model is used here."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from reproproof.vision_review import review_pages, vision_configuration, MAX_PAGE_BYTES

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6WuUAAAAASUVORK5CYII=')
RULES={'title_color':'000000','body_cjk':'SimSun','body_latin':'Times New Roman','table_style':'three-line'}


@contextmanager
def vision_server(value=None, *, finish='stop', redirect=None, status=200):
    received=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            body=self.rfile.read(int(self.headers.get('Content-Length','0')))
            received.append({'path':self.path,'payload':json.loads(body),'authorization':self.headers.get('Authorization')})
            if redirect:
                self.send_response(302);self.send_header('Location',redirect);self.end_headers();return
            response={'choices':[{'finish_reason':finish,'message':{'content':json.dumps(value if value is not None else {'status':'passed','reviewed_pages':[1],'findings':[]})}}],
                      'usage':{'prompt_tokens':12,'completion_tokens':5,'total_tokens':17}}
            data=json.dumps(response).encode()
            self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
    try:yield f'http://127.0.0.1:{server.server_port}/v1',received
    finally:server.shutdown();worker.join(timeout=3);server.server_close()


class VisionReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.page=self.root/'private-local-render.png';self.page.write_bytes(PNG)
        self.env=patch.dict(os.environ,{'LOCAL_VISION_BASE_URL':'','LOCAL_VISION_MODEL_NAME':'','LOCAL_VISION_API_KEY':''});self.env.start();self.addCleanup(self.env.stop)

    def configure(self,url):
        os.environ['LOCAL_VISION_BASE_URL']=url;os.environ['LOCAL_VISION_MODEL_NAME']='local-vision-test-double'

    def test_unconfigured_is_unavailable_and_does_not_fall_back_to_other_models(self):
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'never-use','LOCAL_BASE_URL':'http://127.0.0.1:8000/v1','LOCAL_MODEL_NAME':'other'}),patch('reproproof.vision_review.request.build_opener') as opener:
            result=review_pages([self.page],RULES,self.root/'out')
            self.assertEqual(result['status'],'unavailable');self.assertEqual(result['calls'],[]);opener.assert_not_called()
            self.assertFalse(result['all_pages_reviewed']);self.assertNotIn('never-use',json.dumps(result))

    def test_remote_malformed_and_credentials_urls_are_rejected_before_io(self):
        for index,url in enumerate(['https://example.com/v1','http://192.168.1.1/v1','http://127.0.0.1:8000/private','http://user:password@localhost/v1','http://localhost/v1?key=secret']):
            with self.subTest(url=url),patch('reproproof.vision_review.request.build_opener') as opener:
                self.configure(url);self.assertFalse(vision_configuration()['available'])
                result=review_pages([self.page],RULES,self.root/str(index));self.assertEqual(result['status'],'unavailable');opener.assert_not_called()

    def test_local_payload_contains_only_rules_and_images_not_local_paths_or_keys(self):
        with vision_server() as (url,received):
            self.configure(url);os.environ['LOCAL_VISION_API_KEY']='sentinel-vision-secret'
            result=review_pages([self.page],RULES,self.root/'out')
        self.assertEqual(result['status'],'passed');self.assertTrue(result['all_pages_reviewed']);self.assertTrue(result['human_review_required'])
        self.assertEqual(len(received),1);entry=received[0]
        self.assertEqual(entry['path'],'/v1/chat/completions')
        self.assertEqual(entry['authorization'],'Bearer sentinel-vision-secret')
        payload=json.dumps(entry['payload'],ensure_ascii=False)
        self.assertNotIn(str(self.root),payload);self.assertNotIn(self.page.name,payload);self.assertNotIn('sentinel-vision-secret',payload)
        self.assertIn('待检查材料',entry['payload']['messages'][0]['content'])
        image=next(x for x in entry['payload']['messages'][1]['content'] if x['type']=='image_url')
        self.assertEqual(base64.b64decode(image['image_url']['url'].split(',',1)[1]),PNG)
        saved=(self.root/'out/vision-review.json').read_text(encoding='utf-8')
        self.assertNotIn('sentinel-vision-secret',saved);self.assertNotIn('data:image',saved);self.assertNotIn(self.page.name,saved)

    def test_failed_visual_check_maps_only_registered_repair_actions(self):
        reply={'status':'failed','reviewed_pages':[1],'findings':[{'page':1,'code':'table_background','severity':'error','message':'表头含灰色底纹。','repair':'reexport'},
              {'page':1,'code':'figure_clipped','severity':'error','message':'图的下半部分被裁切。','repair':'fit_figures'}]}
        with vision_server(reply) as (url,_):
            self.configure(url);result=review_pages([self.page],RULES,self.root/'out')
        self.assertEqual(result['status'],'failed');self.assertEqual([a['tool'] for a in result['repair_actions']],['reexport','fit_figures'])

    def test_invalid_partial_or_contradictory_replies_never_pass(self):
        replies=[{'status':'passed','reviewed_pages':[],'findings':[]},
                 {'status':'passed','reviewed_pages':[1],'findings':[{'page':1,'code':'table_rules','severity':'error','message':'bad','repair':'reexport'}]},
                 {'status':'failed','reviewed_pages':[1],'findings':[]},
                 {'status':'failed','reviewed_pages':[1],'findings':[{'page':1,'code':'table_rules','severity':'error','message':'bad','repair':'powershell'}]},
                 {'status':'passed','reviewed_pages':[1],'findings':[],'code':'print(secret)'}]
        for index,reply in enumerate(replies):
            with self.subTest(index=index),vision_server(reply) as (url,_):
                self.configure(url);result=review_pages([self.page],RULES,self.root/str(index))
                self.assertEqual(result['status'],'blocked');self.assertEqual(result['repair_actions'],[]);self.assertFalse(result['all_pages_reviewed'])

    def test_truncated_reply_is_not_a_successful_review(self):
        with vision_server(finish='length') as (url,_):
            self.configure(url);result=review_pages([self.page],RULES,self.root/'out')
        self.assertEqual(result['status'],'blocked');self.assertFalse(result['all_pages_reviewed'])

    def test_all_page_and_byte_limits_fail_before_sending_any_page(self):
        with vision_server() as (url,received):
            self.configure(url)
            result=review_pages([self.page]*7,RULES,self.root/'pages');self.assertEqual(result['status'],'unavailable')
            huge=self.root/'huge.png';huge.write_bytes(PNG+b'\0'*MAX_PAGE_BYTES)
            result=review_pages([huge],RULES,self.root/'single');self.assertEqual(result['status'],'unavailable')
            padded=self.root/'padded.png';padded.write_bytes(PNG+b'\0'*(MAX_PAGE_BYTES-len(PNG)))
            result=review_pages([padded]*5,RULES,self.root/'total');self.assertEqual(result['status'],'unavailable')
            self.assertEqual(received,[])

    def test_unknown_rule_fields_and_paths_are_not_transmitted(self):
        with vision_server() as (url,received):
            self.configure(url)
            for i,rules in enumerate([{**RULES,'api_key':'secret'},{**RULES,'source_path':'C:/private'},dict(RULES,body_cjk='C:/private/font.ttf')]):
                result=review_pages([self.page],rules,self.root/str(i));self.assertEqual(result['status'],'blocked')
            self.assertEqual(received,[])

    def test_redirect_is_not_followed_and_server_errors_do_not_leak_bodies(self):
        with vision_server(redirect='https://example.com/leak') as (url,received):
            self.configure(url);result=review_pages([self.page],RULES,self.root/'out')
        self.assertEqual(len(received),1);self.assertEqual(result['status'],'unavailable');self.assertFalse(result['all_pages_reviewed'])
        self.assertNotIn('example.com',json.dumps(result))

    def test_previous_review_record_is_preserved(self):
        folder=self.root/'out';folder.mkdir();record=folder/'vision-review.json';record.write_text('original evidence')
        with vision_server() as (url,received):
            self.configure(url);result=review_pages([self.page],RULES,folder)
            self.assertEqual(result['status'],'blocked');self.assertEqual(received,[])
        self.assertEqual(record.read_text(),'original evidence')


if __name__=='__main__':unittest.main()
