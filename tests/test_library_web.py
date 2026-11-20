import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import Request,urlopen

from reproproof.web import WorkbenchServer

ROOT=Path(__file__).resolve().parents[1]


class LibraryWebTests(unittest.TestCase):
    def test_library_metadata_edit_export_and_plan_html_are_served_safely(self):
        with TemporaryDirectory() as tmp:
            out=Path(tmp)
            server=WorkbenchServer(ROOT,out,0, auth_required=False)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            base=f"http://127.0.0.1:{server.server_port}"
            def call(path,body=None):
                req=Request(base+path,data=json.dumps(body).encode() if body is not None else None,
                            headers={"Origin":base,"Content-Type":"application/json"})
                with urlopen(req,timeout=5) as r:return r.read().decode(),r.headers
            try:
                server.library.ingest([{"title":"A paper","doi":"10.1234/test","year":2020,"text":"source text","access_level":"fulltext","provider":"arxiv","public":True}],"test")
                body,_=call("/api/library?collection=test");paper=json.loads(body)["papers"][0]
                body,_=call("/api/library/update",{"paper_id":paper["id"],"tags":["read"],"reading_status":"reviewed","notes":"<script>data</script>"})
                self.assertEqual(json.loads(body)["reading_status"],"reviewed")
                body,_=call("/api/library/export",{"collection":"test"});exports=json.loads(body)["exports"]
                self.assertEqual(len(exports),4)
                bib=next(e for e in exports if e["name"].endswith(".bib"))
                text,_=call(bib["url"]);self.assertIn("@misc{",text)
                (out/"plan.html").write_text("<!doctype html><h1>Plan</h1>",encoding="utf-8")
                text,headers=call("/artifacts/plan.html")
                self.assertIn("<h1>Plan</h1>",text)
                self.assertIn("sandbox",headers["Content-Security-Policy"])
            finally:
                server.shutdown();thread.join();server.server_close()
