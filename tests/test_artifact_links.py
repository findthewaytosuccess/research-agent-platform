"""Real HTTP evidence navigation, including traversal and injected markup."""
from html.parser import HTMLParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.request import urlopen

from reproproof.web import WorkbenchServer

ROOT=Path(__file__).resolve().parents[1]


class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[];self.scripts=0
    def handle_starttag(self,tag,attrs):
        if tag=='a':self.links.append(dict(attrs).get('href'))
        if tag=='script':self.scripts+=1


class ArtifactLinksTests(unittest.TestCase):
    def test_report_links_open_sources_and_frozen_experiment(self):
        with TemporaryDirectory() as temp:
            out=Path(temp);study=out/'agent-test';experiment=study/'experiment/checks/run-test'
            experiment.mkdir(parents=True)
            (study/'documents.json').write_text(json.dumps([{'title':'方法A','text':'均值口径'},{'title':'方法B','text':'最好值口径'}],ensure_ascii=False),encoding='utf-8')
            (experiment/'report.md').write_text('均值2/3；最好值1/3；I1从胜变负。',encoding='utf-8')
            (study/'research.md').write_text('[方法A](documents.json) [方法B](documents.json) [核验报告](experiment/checks/run-test/report.md)',encoding='utf-8')
            server=WorkbenchServer(ROOT,out,0, auth_required=False);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                base=f'http://127.0.0.1:{server.server_port}'
                with urlopen(base+'/artifacts/agent-test/research.md') as r:body=r.read().decode('utf-8')
                parser=Links();parser.feed(body);self.assertEqual(len(parser.links),3)
                for link in parser.links:
                    with urlopen(base+link) as r:self.assertEqual(r.status,200)
                with urlopen(base+parser.links[-1]) as r:self.assertIn('I1',r.read().decode('utf-8'))
            finally:server.shutdown();server.server_close();thread.join()

    def test_report_cannot_turn_private_paths_or_markup_into_links(self):
        from reproproof.web import artifact_body_html
        with TemporaryDirectory() as temp:
            out=Path(temp);study=out/'agent';study.mkdir()
            hidden=out/'private-uploads/chat';hidden.mkdir(parents=True);(hidden/'source.txt').write_text('private')
            body='<script>alert(1)</script> [unsafe](javascript:alert) [hidden](../private-uploads/chat/source.txt) [outside](../../secret.txt)'
            html=artifact_body_html(body,study/'research.md',out)
            parser=Links();parser.feed(html)
            self.assertEqual(parser.links,[]);self.assertEqual(parser.scripts,0)
