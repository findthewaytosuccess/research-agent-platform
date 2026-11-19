"""Integration boundaries that can accidentally turn a successful command into a false scientific result."""

import json
import tempfile
import unittest
from pathlib import Path

from reproproof.harness.catalog import Catalog, plugin_process
from reproproof.harness.experiment import generated, assess, validate_expression
from reproproof.harness.runtime import replay, verify
from reproproof.harness.reading import acquire
from reproproof.research_runtime.store import Registry

ROOT = Path(__file__).resolve().parents[1]


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cat = Catalog(self.root)

    def test_plugin_generation_independent_worker_and_split(self):
        package = self.cat.install(ROOT / "examples/harness/forecast")
        spec = self.cat.entries()[package + ".compare"]
        ds = self.cat.dataset(ROOT / "examples/harness/forecast/example.csv")
        meta = self.cat.datasets()[ds]
        self.assertFalse(meta["public"])
        rows = self.cat.rows(meta)
        params = {"time_column": "year", "value_column": "measurement"}
        attempt = self.root / "attempt"
        attempt.mkdir()
        result = plugin_process(
            Path(spec["base"]),
            dict(
                action="call", name=spec["name"], arguments=params, rows=rows, start=4
            ),
            attempt,
        )
        stats = assess(result, rows, params, attempt)
        reg = Registry(self.root / "registry", "example")
        reg.init()
        raw = (ROOT / "examples/harness/forecast/example.csv").read_bytes()
        receipt = verify(reg, attempt, raw, params, result, stats, 60)
        self.assertTrue(receipt["metrics_ref"])
        self.assertEqual(replay(raw, params, result)["persistence"]["MAE"], 2)
        self.cat.enable(package, False)
        self.assertNotIn(package + ".compare", self.cat.entries())
        self.assertTrue((attempt / "comparison.pdf").is_file())

    def test_generated_program_and_partial_coverage(self):
        args = {"time_column": "year", "value_column": "x"}
        rows = [{"year": str(i), "x": str(i)} for i in range(10)]
        predictions = generated(
            {"last": "history[-1]", "drift": "2*history[-1]-history[-2]"},
            list(range(10)),
            8,
            self.root,
            10,
        )
        result = assess(predictions, rows, args, self.root)
        self.assertEqual(result["metrics"][0]["MAE"], 0)
        with self.assertRaises(ValueError):
            assess(predictions[1:], rows, args, self.root)
        for expr in (
            "history.clear()",
            "math.sqrt(1)",
            "history[0].real",
            "[1]*100000000",
        ):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                validate_expression(expr)

    def test_mcp_measurements_bound_to_rows_not_model_numbers(self):
        from reproproof.harness.provenance import bind_measurements

        path = self.root / "step-01"
        path.mkdir()
        (path / "observation.json").write_text(
            json.dumps({"selected": [{"x": "2.00"}, {"x": "5.61"}]})
        )
        schema = {
            "properties": {"values": {"type": "array", "items": {"type": "number"}}}
        }
        records = [
            dict(
                step=1,
                tool="table.inspect",
                status="observed",
                folder="step-01",
                ref="source@1",
            )
        ]
        with self.assertRaises(ValueError):
            bind_measurements(schema, {"values": [2.01, 5.6]}, self.root, records)
        actual, links = bind_measurements(
            schema, {"values": {"from_step": 1, "column": "x"}}, self.root, records
        )
        self.assertEqual(actual, {"values": [2.0, 5.61]})
        self.assertEqual(links["values"]["artifact_ref"], "source@1")

    def test_mismatched_mirror_and_skill_only(self):
        p = self.root / "public-mirror"
        p.mkdir()
        (p / "1706.03762.json").write_text(
            json.dumps({"arxiv_id": "1706.03762", "title": "Other paper"})
        )
        paper = dict(
            arxiv_id="1706.03762",
            title="Intended paper",
            access_level="abstract",
            public=True,
        )
        self.assertEqual(
            acquire(paper, self.root, self.root, None, False), "identity_mismatch"
        )
        self.assertEqual(paper["access_level"], "abstract")
        f = self.root / "SKILL.md"
        f.write_text(
            "---\nname: causal-check\ndescription: Inspect temporal direction\n---\nUse earlier observations.",
            encoding="utf8",
        )
        key = self.cat.install(f)
        self.assertEqual(self.cat.entries()[key + "/causal-check"]["kind"], "skill")
