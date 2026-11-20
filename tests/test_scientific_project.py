import tempfile
import unittest
from pathlib import Path

from reproproof.orchestration.pi_rpc import installation
from reproproof.orchestration.runtime import score, submit
from reproproof.research_runtime.store import Registry


class ScientificProjectTests(unittest.TestCase):
    def test_workbench_submit_controls_exist(self):
        from html.parser import HTMLParser
        import re

        class Controls(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids = set()

            def handle_starttag(self, tag, attrs):
                ident = dict(attrs).get("id")
                if ident:
                    self.ids.add(ident)

        page = (
            Path(__file__).resolve().parents[1] / "reproproof/static/deep.html"
        ).read_text(encoding="utf8")
        controls = Controls()
        controls.feed(page)
        self.assertFalse(set(re.findall(r"\$\('([\w-]+)'\)", page)) - controls.ids)

    def test_rpc_completion_is_correlated_and_waits_for_settlement(self):
        from reproproof.orchestration.rpc_state import Lifecycle

        a, b = Lifecycle("a"), Lifecycle("b")
        self.assertFalse(b.consume({"id": "a", "type": "response", "success": True}))
        self.assertFalse(a.consume({"id": "a", "type": "response", "success": True}))
        self.assertFalse(a.consume({"type": "agent_end"}))
        self.assertTrue(a.consume({"type": "agent_settled"}))
        self.assertTrue(
            b.consume(
                {
                    "id": "b",
                    "type": "response",
                    "success": True,
                    "data": {"disposition": "handled"},
                }
            )
        )
        self.assertFalse(b.settled)
        with self.assertRaises(ValueError):
            Lifecycle("c").consume({"id": "c", "type": "response", "success": False})

    def test_independent_scoring_rejects_incomplete_and_nonfinite(self):
        for pred in ({}, {"m": [1]}, {"m": [float("nan"), 2]}):
            with self.subTest(pred=pred), self.assertRaises(ValueError):
                score(pred, [1, 2], ["m"])
        self.assertEqual(score({"m": [2, 3]}, [1, 2], ["m"])["m"]["MAE"], 1)

    def test_frozen_project_runtime_and_idempotent_repeat(self):
        try:
            installation()
        except ValueError as exc:
            self.skipTest(str(exc))
        code = {
            "main.js": "exports.predict=(train,x)=>({line:x.map(v=>require('./line').f(v))})",
            "line.js": "exports.f=x=>2*x+1",
        }
        data = {"train": [[0, 1], [1, 3]], "x": [2, 3]}
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            reg = Registry(root / "registry", "scitest")
            reg.init()
            result = submit(reg, root / "run", code, data, [5, 7], ["line"], 25)
            self.assertEqual(result["metrics"]["line"]["MAE"], 0)
            self.assertEqual(
                result["run_id"],
                submit(reg, root / "run", code, data, [5, 7], ["line"], 25)["run_id"],
            )
