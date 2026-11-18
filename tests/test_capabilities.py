import copy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.capabilities import inspect_case, hypothesis_for, list_capabilities


ROOT = Path(__file__).resolve().parents[1]


class CapabilityTests(unittest.TestCase):
    def test_supplied_protocols_ready_without_execution(self):
        with patch("reproproof.adapters.ode_decay.produce", side_effect=AssertionError("must not execute")):
            for case in ("ode/pass.json", "ode/coarse.json", "table/mean.json", "jssp/pass.json", "jssp/overlap.json"):
                with self.subTest(case=case):
                    result = inspect_case(ROOT / "examples" / case)
                    self.assertTrue(result["ready"], result["gaps"])
        self.assertEqual({item["name"] for item in list_capabilities()},
                         {"ode_decay", "table_summary", "jssp_schedule", "paired_comparison"})

    def inspect_modified(self, mutate):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / "examples/ode", root / "ode")
            path = root / "ode/pass.json"
            protocol = json.loads(path.read_text(encoding="utf-8"))
            mutate(protocol)
            path.write_text(json.dumps(protocol), encoding="utf-8")
            return inspect_case(path)

    def test_unknown_adapter_wrong_mode_missing_data_and_traversal(self):
        mutations = [lambda p: p.update(adapter="arbitrary_module"),
                     lambda p: p.update(mode="audit"),
                     lambda p: p.update(source="missing.md"),
                     lambda p: p.update(source="../outside.md")]
        for mutate in mutations:
            result = self.inspect_modified(mutate)
            self.assertFalse(result["ready"])
            self.assertTrue(result["gaps"])

    def test_bool_nonfinite_oversize_and_unknown_parameters_rejected(self):
        mutations = [lambda p: p["parameters"].update(steps=True),
                     lambda p: p["parameters"].update(steps=20001),
                     lambda p: p["parameters"].update(k=float("nan")),
                     lambda p: p["parameters"].update(unreviewed_script="x.py"),
                     lambda p: p["claim"].update(absolute_tolerance=-1),
                     lambda p: p["claim"].update(absolute_tolerance=True)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                self.assertFalse(self.inspect_modified(mutate)["ready"])

    def test_missing_csv_column_blocks_before_execution(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / "examples/table", root / "table")
            (root / "table/measurements.csv").write_text("wrong_column\n1\n", encoding="utf-8")
            result = inspect_case(root / "table/mean.json")
            self.assertFalse(result["ready"])
            self.assertTrue(any("CSV" in gap for gap in result["gaps"]))

    def test_hypothesis_does_not_invent_unknown_conditions(self):
        protocol = inspect_case(ROOT / "examples/table/mean.json")["protocol"]
        hypothesis = hypothesis_for(protocol)
        self.assertEqual(hypothesis["status"], "proposed")
        self.assertTrue(all(v is None for v in hypothesis["unknown_conditions"].values()))
        self.assertIn("独立", hypothesis["next_experiment"])
        self.assertIsNone(hypothesis_for({"adapter": "unregistered", "claim": {}}))
        invalid = copy.deepcopy(protocol)
        invalid["claim"]["expected"] = True
        self.assertIsNone(hypothesis_for(invalid))


if __name__ == "__main__":
    unittest.main()
