import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from scripts.repository_safety import Audit,ignored,ignore_rules

ROOT=Path(__file__).resolve().parents[1]

class RepositorySafetyTests(unittest.TestCase):
    def test_ignore_runtime_but_keep_required_inputs_and_receipts(self):
        rules=ignore_rules(ROOT)
        for name in ['.env','.env.local','runs/private-uploads/a.csv','runs/old-package/.env.example','output/.env.example','output/paper.pdf','.venv/pyvenv.cfg','models/a.gguf','foo.sqlite','nested/__pycache__/a.pyc','cookies.json']:
            self.assertTrue(ignored(name,rules),name)
        for name in ['.env.example','.artifact-runtime.example.json','mcp.servers.example.json','examples/paired/scheduling.csv','templates/ccf-a/originals/elsarticle.zip','verified_examples/demo/stdout.log','release_evidence/python-tests.log','reproproof/web.py']:
            self.assertIsNone(ignored(name,rules),name)

    def test_real_secret_match_is_redacted_and_not_reviewable(self):
        with TemporaryDirectory() as tmp,patch.dict('os.environ',{'PREFLIGHT_TEST_SECRET':'synthetic'+str(581729)}):
            root=Path(tmp);(root/'.github').mkdir();body=('value = '+repr('synthetic'+str(581729))).encode()
            (root/'.github/security-review.json').write_text(json.dumps({'files':[{'path':'config.py','sha256':hashlib.sha256(body).hexdigest(),'allowed_rules':['matches_secret_environment_variable'],'reason':'must not bypass'}]}))
            audit=Audit(root);audit.blob('config.py',body);audit.apply_reviews()
            self.assertTrue(any(x['rule']=='matches_secret_environment_variable' for x in audit.findings))
            self.assertNotIn('synthetic'+str(581729),json.dumps(audit.findings))

    def test_nested_archive_text_is_scanned_without_extraction(self):
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w') as archive:archive.writestr('word/document.xml','prefix '+'sk-'+'a'*32)
        audit=Audit(ROOT);audit.blob('example.docx',buffer.getvalue())
        self.assertTrue(any(x['rule']=='provider_token' and '!word/document.xml' in x['path'] for x in audit.findings))

    def test_hash_bound_review_expires_on_file_change(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.github').mkdir();body=b'some_binary\x00data'
            (root/'.github/security-review.json').write_text(json.dumps({'files':[{'path':'fixture.bin','sha256':hashlib.sha256(body).hexdigest(),'allowed_rules':['unknown_binary_requires_review'],'reason':'reviewed fixture'}]}))
            audit=Audit(root);audit.blob('fixture.bin',body);self.assertEqual(len(audit.apply_reviews()),1);self.assertFalse(audit.findings)
            changed=Audit(root);changed.blob('fixture.bin',body+b'changed');self.assertFalse(changed.apply_reviews());self.assertTrue(changed.findings)

    def test_unquoted_database_password_is_not_missed(self):
        audit=Audit(ROOT);audit.blob('config.yaml',('database_'+'password'+': '+'nonpublic'+str(47293)).encode())
        self.assertTrue(any(x['rule']=='unquoted_credential_candidate' for x in audit.findings))
        empty=Audit(ROOT);empty.blob('.env.example',b'EXAMPLE_API_KEY=\nMODEL_NAME=local\nEXAMPLE_TOKEN=\n')
        self.assertFalse(empty.findings)

    def test_index_scan_does_not_trust_gitignore_alone(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'.gitignore').write_text('*.db\n');(root/'chat.db').write_text('not even a real database')
            audit=Audit(root);audit.check_ignored=True;audit.files(['chat.db'])
            self.assertTrue(any(x['rule']=='tracked_runtime_or_sensitive_path' for x in audit.findings))

if __name__=='__main__':unittest.main()
