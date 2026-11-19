"""Generated local-only inputs and subprocess helpers for runtime acceptance."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
from scripts.demo_research_workflow import FIXTURE_TEXT, fixture_binding, fixture_plan
from reproproof.research_runtime import ledger
from reproproof.research_runtime.contracts import Fault, canonical
from reproproof.research_runtime.store import Registry


def receipt(case, **values):
    """Optional, exclusive evidence capture for the maintainer's acceptance run."""
    folder = os.getenv("REPROPROOF_TEST_RECEIPTS")
    if folder:
        with (Path(folder) / (case + ".json")).open("x", encoding="utf-8") as f:
            json.dump(values, f, ensure_ascii=False, indent=2)


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base / "source"
        self.src.mkdir()
        self.project = "fixture"
        self.reg = Registry(self.base / "registry", self.project)
        self.reg.init()
        self.note = self.src / "source.txt"
        self.note.write_bytes((FIXTURE_TEXT + "\n").encode())
        self.csv = self.src / "sample.csv"
        self.csv.write_bytes(b"sample,value\n1,2\n2,4\n3,6\n")
        self.text = self.reg.register(self.note, "source")["record"]["ref"]
        self.table = self.reg.register(self.csv, "table")["record"]["ref"]

    def setup_run(self, ids=None, change=None, create=True):
        plan = fixture_plan()
        if ids:
            plan["tasks"] = [t for t in plan["tasks"] if t["id"] in ids]
            plan["topological_order"] = [t["id"] for t in plan["tasks"]]
        path = self.src / "plan.json"
        path.write_bytes(canonical(plan))
        pr = self.reg.register(path)["record"]["ref"]
        binding = fixture_binding(self.project, pr, self.text, self.table)
        if ids:
            binding["bindings"] = [b for b in binding["bindings"] if b["task_id"] in ids]
        if change:
            change(binding)
        path = self.src / "binding.json"
        path.write_bytes(canonical(binding))
        return ledger.create(self.reg, path, "request")["run_id"] if create else (path, binding)

    def cli(self, command, *args, expected=0):
        p = subprocess.run(
            [
                sys.executable,
                str(ROOT / "start.py"),
                command,
                "--registry",
                str(self.reg.root),
                "--project-id",
                self.project,
                *map(str, args),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=240,
        )
        self.assertEqual(p.returncode, expected, p.stderr or p.stdout[-1300:])
        if expected == 2:
            self.assertEqual(p.stdout, "")
            return p.stderr
        return json.loads(p.stdout)

    def fault(self, code, fn, *args):
        with self.assertRaises(Fault) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.code, code)
