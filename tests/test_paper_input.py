import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.paper_input import extract_references, resolve_reference, _pdf


class PaperInputTests(unittest.TestCase):
    def test_explicit_identifiers_and_private_snapshot(self):
        self.assertEqual(extract_references("复现 https://arxiv.org/abs/1904.09237v1"), ["arxiv:1904.09237v1"])
        self.assertEqual(extract_references("arxiv:1904.09237 与 DOI 10.48550/arxiv.1904.09237"), ["arxiv:1904.09237"])
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"notes.md";path.write_text("method evidence",encoding="utf-8")
            paper=resolve_reference(str(path),Path(tmp)/"snapshot",False)
            self.assertFalse(paper["public"])
            self.assertNotEqual(paper["raw_path"],str(path))
            path.write_text("changed",encoding="utf-8")
            self.assertEqual(Path(paper["raw_path"]).read_text(encoding="utf-8"),"method evidence")

    def test_no_network_and_arbitrary_urls_fail_before_request(self):
        with TemporaryDirectory() as tmp, patch("reproproof.paper_input._read_url") as request:
            with self.assertRaises(ValueError):
                resolve_reference("arxiv:1904.09237",Path(tmp),False)
            request.assert_not_called()
        for url in ("http://127.0.0.1/private.pdf","https://arxiv.org.evil/pdf/1904.09237","https://arxiv.org/pdf/1904.09237?token=x"):
            with self.assertRaises(ValueError):
                _pdf(url)

    def test_unknown_title_is_not_guessed_as_verified_paper(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                resolve_reference("a vague paper title",Path(tmp),False)
