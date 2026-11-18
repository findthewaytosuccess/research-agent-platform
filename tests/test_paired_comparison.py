import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from reproproof.adapters import paired_comparison as paired
from reproproof.capabilities import inspect_case
from reproproof.engine import replay, run_case
from reproproof.paired_study import run_paired
from reproproof.research import investigate
from reproproof.protocol_scope import protocol_alignment

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
BASE = {"unit_column": "unit", "method_column": "method", "repeat_column": "repeat", "value_column": "value",
        "candidate": "A", "baselines": ["B"], "direction": "lower", "missing": "reject", "candidate_repeats": 1}
CLAIM = {"min_win_rate": 0.5, "rule": "mean"}


class PairedTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.csv = self.root / "introduced.csv"

    def sample(self, rows):
        self.csv.write_text("unit,method,repeat,value\n" + rows, encoding="utf-8")

    def run_design(self, **overrides):
        return run_paired(self.csv, self.root, {**BASE, **overrides}, CLAIM)

    def test_two_domains_through_real_runner_and_portable_replay(self):
        for domain, changed in (("scheduling", "I1"), ("filtering", "T1")):
            case = EXAMPLES / "paired" / (domain + ".json")
            self.assertTrue(inspect_case(case)["ready"])
            run = run_case(case, self.root)
            bundle = Path(run["run_dir"])
            report = replay(bundle)
            self.assertTrue(report["verification_recomputed"])
            self.assertEqual(report["status"], "supported")
            m = report["metrics"]
            self.assertEqual([m["mean"]["win_rate"], m["best"]["win_rate"]], ["2/3", "1/3"])
            self.assertEqual(m["changed_units"], [changed])
            self.assertIn("66.67%", (bundle / "report.md").read_text(encoding="utf-8"))

    def test_multiple_baselines_lower_higher_and_equivalent_repeats(self):
        self.sample("1,A,1,4\n1,A,2,8\n1,B,1,3\n1,B,2,9\n1,C,1,4\n1,C,2,6\n")
        for direction, mean, best in (("lower", "loss", "loss"), ("higher", "tie", "loss")):
            result = self.run_design(baselines=["B", "C"], direction=direction, candidate_repeats=2, baseline_repeats=2)
            self.assertEqual(result["status"], "mismatch")
            row = result["metrics"]["per_unit"][0]
            self.assertEqual(row["candidate"], "6")
            self.assertEqual([row["mean"]["outcome"], row["best"]["outcome"]], [mean, best])

    def test_incomplete_policy_reports_denominators_and_retains_exclusions(self):
        self.sample("a,A,1,3\na,B,1,4\na,B,2,4\nb,A,1,1\nb,B,1,9\nc,B,1,3\nother,X,1,5\n")
        strict = self.run_design(baseline_repeats=2)
        self.assertEqual(strict["status"], "insufficient_evidence")
        complete = self.run_design(missing="complete", baseline_repeats=2)
        self.assertEqual(complete["status"], "supported")
        self.assertEqual((complete["metrics"]["units_paired"], complete["metrics"]["units_observed"]), (1, 3))
        self.assertEqual(set(complete["metrics"]["excluded"]), {"b", "c"})

    def test_invalid_rows_and_header_are_blocked_no_empty_win(self):
        for rows in ("a,A,1,1\na,A,1,2\na,B,1,9\n", "a,A,1,NaN\na,B,1,4\n", "a,A,,2\na,B,1,3\n",
                     "a,A,1,not_numeric\n", 'a,A,1,"unclosed\n'):
            with self.subTest(rows=rows):
                self.sample(rows)
                result = self.run_design()
                self.assertEqual(result["status"], "blocked")
                self.assertFalse(result["verification_recomputed"])
        self.sample("a,A,1,1\n")
        self.assertEqual(self.run_design(missing="complete")["status"], "insufficient_evidence")

    def test_independent_check_rejects_changed_observation(self):
        self.sample("a,A,1,0.1\na,B,1,0.2\n")
        inputs = {"table": self.csv}
        observation = paired.produce(inputs, BASE)
        for section, key, value in (("mean", "outcome", "loss"), ("best", "reference", "1"), ("repeat_counts", "B", True)):
            changed = copy.deepcopy(observation)
            changed["rows"][0][section][key] = value
            self.assertEqual(paired.verify(inputs, BASE, CLAIM, changed)["status"], "insufficient_evidence")

    def test_cli_explicit_best_rule_and_custom_columns(self):
        cmd = [sys.executable, "start.py", "compare-paired", "examples/paired/scheduling.csv",
               "--unit-column", "instance", "--value-column", "makespan", "--candidate", "DF", "--baseline", "Base",
               "--baseline-repeats", "2", "--direction", "lower", "--rule", "best", "--min-win-rate", "0.5",
               "--out", str(self.root)]
        run = subprocess.run(cmd, cwd=ROOT, text=True, encoding="utf-8", capture_output=True, check=True)
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual(result["metrics"]["best"]["win_rate"], "1/3")
        self.assertTrue(result["verification_recomputed"])


class ProtocolAlignmentTests(unittest.TestCase):
    def test_conflicting_threshold_or_statistic_blocks(self):
        table = inspect_case(EXAMPLES / "table/mean.json")["protocol"]
        self.assertFalse(protocol_alignment("导热率均值是否等于 5？", table)[0])
        self.assertFalse(protocol_alignment("导热率最大值是多少？", table)[0])
        self.assertTrue(protocol_alignment("导热率均值是否等于 2.2？", table)[0])
        case = inspect_case(EXAMPLES / "paired/scheduling.json")["protocol"]
        self.assertFalse(protocol_alignment("比较工期的严格胜率是否达到 80%？", case)[0])
        self.assertFalse(protocol_alignment("对配对数据，按最好一次比较工期", case)[0])
        self.assertTrue(protocol_alignment("比较工期的严格胜率是否达到 1/2？", case)[0])

    def test_irrelevant_material_mean_never_attached_to_kalman(self):
        with TemporaryDirectory() as temp:
            result = investigate("请核验卡尔曼滤波是否降低系统估计误差", [EXAMPLES / "open_question/kalman_bibliography.md"],
                                 "offline", Path(temp), cases=[EXAMPLES / "table/mean.json"])
            plan = json.loads((Path(result["study_dir"]) / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual(result["subclaims"], [])
            self.assertNotIn("2.2", plan["hypotheses"][0]["statement"])
            self.assertEqual(plan["hypotheses"][0]["citations"], [])
            self.assertIn("不匹配", plan["stop_reason"])

    def test_declared_prediction_pins_protocol_not_bibliographic_references(self):
        with TemporaryDirectory() as temp:
            result = investigate("材料导热率的均值是否为 2.2？", [EXAMPLES / "open_question/field_note.md",
                                EXAMPLES / "open_question/kalman_bibliography.md"], "offline", Path(temp),
                                cases=[EXAMPLES / "table/mean.json"])
            folder = Path(result["study_dir"])
            h = json.loads((folder / "plan.json").read_text(encoding="utf-8"))["hypotheses"][0]
            self.assertEqual(h["claim_origin"]["protocol_id"], "material-a-mean")
            self.assertFalse(h["citations"])
            lines = (folder / "corpus.txt").read_text(encoding="utf-8").splitlines()
            self.assertTrue(h["context_lines"])
            self.assertTrue(all(lines[i-1].startswith("[S1:") for i in h["context_lines"]))


if __name__ == "__main__":
    unittest.main()
