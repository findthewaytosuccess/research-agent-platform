import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.reproduction_runner import run_recipe, replay_recipe, list_recipes, ReproductionError


HAS_PLOT = importlib.util.find_spec("matplotlib") is not None


@unittest.skipUnless(HAS_PLOT, "Use the project environment with matplotlib")
class ReproductionRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.result = run_recipe("adam_counterexample", Path(cls.temp.name))
        cls.bundle = Path(cls.result["run_dir"])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_real_subprocess_and_independent_replay_support_limited_claim(self):
        self.assertEqual(self.result["status"], "supported")
        self.assertEqual(self.result["verification"]["rows_checked"], 12000)
        self.assertEqual(self.result["metrics"]["adam"]["endpoint"], 1)
        self.assertLess(self.result["metrics"]["amsgrad"]["endpoint"], -.99)
        replay = replay_recipe(self.bundle)
        self.assertTrue(replay["verification_recomputed"])
        self.assertEqual(replay["metrics"], self.result["metrics"])
        self.assertTrue((self.bundle / "curves.svg").is_file())
        self.assertIn("不是整篇", (self.bundle / "report.md").read_text(encoding="utf-8"))

    def test_bad_parameters_and_unregistered_code_are_rejected(self):
        with TemporaryDirectory() as temp:
            for params in ({"steps": True}, {"steps": 999999}, {"C": float("inf")}, {"alpha": 2}, {"module": "os"}):
                with self.subTest(params=params), self.assertRaises(ReproductionError):
                    run_recipe("adam_counterexample", Path(temp), params)
            with self.assertRaises(ReproductionError):
                run_recipe("user_script.py", Path(temp))
            self.assertEqual(list(Path(temp).iterdir()), [])

    def copy(self, folder):
        import shutil
        target = Path(folder) / self.bundle.name
        shutil.copytree(self.bundle, target)
        return target

    def test_tampered_metrics_and_protocol_fail_integrity_checks(self):
        for filename in ("raw/worker-metrics.json", "protocol.json", "report.md"):
            with self.subTest(filename=filename), TemporaryDirectory() as temp:
                bundle = self.copy(temp)
                (bundle / filename).write_text("{}", encoding="utf-8")
                result = replay_recipe(bundle)
                self.assertEqual(result["status"], "integrity_error")
                self.assertFalse(result["verification_recomputed"])

    def test_even_resigned_forged_raw_metrics_are_independently_rejected(self):
        with TemporaryDirectory() as temp:
            bundle = self.copy(temp)
            path = bundle / "raw/worker-metrics.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["adam"]["endpoint"] = -1
            path.write_text(json.dumps(data), encoding="utf-8")
            manifest_path = bundle / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["files"]["raw/worker-metrics.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = replay_recipe(bundle)
            self.assertEqual(result["status"], "integrity_error")
            self.assertIn("reported metric differs", result["reason"])

    def test_manifest_paths_cannot_escape_bundle(self):
        with TemporaryDirectory() as temp:
            bundle = self.copy(temp)
            manifest_path = bundle / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["files"]["../outside.txt"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = replay_recipe(bundle)
            self.assertEqual(result["status"], "integrity_error")
            self.assertIn("escapes", result["reason"])

    def test_credentials_are_not_inherited_by_worker(self):
        import subprocess
        actual = subprocess.run
        captured = []
        def audited(*args, **kwargs):
            captured.append(kwargs["env"])
            return actual(*args, **kwargs)
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"DEEPSEEK_APIKEY": "do-not-inherit", "TYPESAFE_API_KEY": "also-private"}), \
                patch("reproproof.reproduction_runner.subprocess.run", side_effect=audited):
            result = run_recipe("adam_counterexample", Path(temp), {"steps": 30})
        self.assertEqual(len(captured), 1)
        self.assertNotIn("DEEPSEEK_APIKEY", captured[0])
        self.assertNotIn("TYPESAFE_API_KEY", captured[0])
        self.assertTrue(result["verification"]["verification_recomputed"])

    def test_recipe_describes_design_choices_and_detached_source_records(self):
        recipe = list_recipes()[0]
        self.assertEqual(recipe["paper_ids"], ["arxiv:1904.09237"])
        self.assertIn("reviewed", recipe["parameter_sources"]["alpha"])
        recipe["source_refs"][0]["fact"] = "modified"
        self.assertNotEqual(list_recipes()[0]["source_refs"][0]["fact"], "modified")


if __name__ == "__main__":
    unittest.main()
