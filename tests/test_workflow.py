"""Real offline workflows and explicitly labelled model-protocol test doubles."""
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.research import investigate


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
SOURCES = [EXAMPLES / "open_question/field_note.md", EXAMPLES / "open_question/review_note.md"]
QUESTION = "材料 A 的三次导热率均值是否为 2.2？性能比较还缺什么证据？"


class ScriptedModel:
    """Protocol fixture only: this never contacts DeepSeek or a local service."""
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []
        self.requests = []

    def __call__(self, messages):
        self.requests.append(list(messages))
        return next(self.replies)


def action(name, **arguments):
    return {"action": name, "arguments": arguments}


def model_prefix():
    return [action("read_lines", start=1, end=2), action("inspect_case", case_id="C1"),
            action("hypothesize", statement="协议限定的 A 组均值为 2.2。",
                   prediction="独立重算值在预设容差内。", falsification="重算超出容差则反驳。",
                   next_experiment="取得第二批独立样本比较批次差异。", citations=[1, 2]),
            action("design_experiment", case_id="C1", method="冻结 CSV 后计算均值并独立重算。",
                   controls="冻结筛选、目标列及容差。", missing_evidence="外推还需校准与独立样本。"),
            action("execute", case_id="C1")]


def artifacts(run):
    study = Path(run["study_dir"])
    return (json.loads((study / "plan.json").read_text(encoding="utf-8")),
            json.loads((study / "trace.json").read_text(encoding="utf-8")),
            (study / "research.md").read_text(encoding="utf-8"))


class WorkflowTests(unittest.TestCase):
    def test_same_materials_branch_on_available_data_and_protocol(self):
        with TemporaryDirectory() as temp:
            missing = investigate(QUESTION, SOURCES, "offline", Path(temp))
            ready = investigate(QUESTION, SOURCES, "offline", Path(temp), cases=[EXAMPLES / "table/mean.json"])
            missing_plan, missing_trace, _ = artifacts(missing)
            ready_plan, ready_trace, report = artifacts(ready)
            self.assertEqual(missing["subclaims"], [])
            self.assertIn("read_lines", [item["action"] for item in missing_trace])
            self.assertNotIn("execute", [item["action"] for item in missing_trace])
            self.assertTrue(missing_plan["hypotheses"])
            self.assertIn("缺少", missing_plan["stop_reason"])
            self.assertEqual(ready["subclaims"][0]["status"], "supported")
            self.assertIs(ready["subclaims"][0]["verification_recomputed"], True)
            self.assertEqual(ready["subclaims"][0]["metrics"]["checked_value"], "2.2")
            self.assertIn("S1:L", report)
            self.assertIn("S2:L", report)
            self.assertTrue(ready_plan["experiment_executed"])
            actions = [item["action"] for item in ready_trace]
            self.assertLess(actions.index("inspect_case"), actions.index("execute"))
            self.assertLess(actions.index("execute"), actions.index("verify"))
            self.assertLess(actions.index("verify"), actions.index("report"))

    def test_trace_states_do_not_retroactively_include_future_observations(self):
        with TemporaryDirectory() as temp:
            run = investigate(QUESTION, SOURCES, "offline", Path(temp), cases=[EXAMPLES / "table/mean.json"])
            _, trace, _ = artifacts(run)
            self.assertEqual(trace[0]["state_before"]["hypotheses"], [])
            self.assertEqual(trace[0]["state_before"]["inspected"], {})
            self.assertEqual(trace[0]["state_before"]["verified"], {})
            executed = next(row for row in trace if row["action"] == "execute")
            self.assertEqual(executed["state_before"]["executed"], [])
            self.assertEqual(executed["state_after"]["verified"], {})
            self.assertIn("C1", trace[-1]["state_after"]["verified"])
            for entry in trace:
                self.assertEqual(entry["state_after"]["actions_remaining"],
                                 entry["state_before"]["actions_remaining"] - 1)

    def test_action_and_experiment_budgets_preserve_reviewable_partial_reports(self):
        with TemporaryDirectory() as temp:
            for kwargs in ({"max_actions": 1}, {"max_experiments": 0}):
                with self.subTest(kwargs=kwargs):
                    run = investigate(QUESTION, SOURCES, "offline", Path(temp),
                                      cases=[EXAMPLES / "table/mean.json"], **kwargs)
                    plan, trace, report = artifacts(run)
                    self.assertLessEqual(len(trace), kwargs.get("max_actions", 16))
                    self.assertEqual(run["subclaims"], [])
                    self.assertIn("预算", plan["stop_reason"])
                    self.assertIn("停止原因", report)
                    self.assertNotIn("execute", [entry["action"] for entry in trace])

    def test_uncovered_field_and_empty_sources_still_design_experiments(self):
        with TemporaryDirectory() as temp:
            for sources in ([EXAMPLES / "open_question/kalman_bibliography.md"], []):
                with self.subTest(sources=sources):
                    run = investigate("线性滤波估计误差怎样验证？", sources, "offline", Path(temp))
                    plan, trace, report = artifacts(run)
                    self.assertTrue(plan["hypotheses"])
                    hypothesis = plan["hypotheses"][0]
                    for field in ("statement", "prediction", "falsification", "next_experiment"):
                        self.assertTrue(hypothesis[field])
                    self.assertTrue(plan["experiments"])
                    self.assertFalse(plan["experiment_executed"])
                    self.assertEqual(run["subclaims"], [])
                    self.assertIn("题录仅支持", report)
                    self.assertEqual(trace[-1]["action"], "report")

    def test_unknown_adapter_is_explained_without_execution(self):
        with TemporaryDirectory() as temp:
            run = investigate("未注册方法应该补齐什么证据？", SOURCES, "offline", Path(temp),
                              cases=[EXAMPLES / "open_question/unsupported.json"])
            plan, trace, report = artifacts(run)
            self.assertEqual(run["subclaims"], [])
            self.assertTrue(plan["hypotheses"])
            self.assertIn("没有注册", plan["stop_reason"])
            self.assertNotIn("execute", [row["action"] for row in trace])
            self.assertIn("停止原因", report)

    def test_model_fabricated_citation_and_unlisted_tool_fail_closed(self):
        bad_citation = [action("read_lines", start=1, end=1),
                        action("hypothesize", statement="假说", prediction="预测", falsification="反驳",
                               next_experiment="补实验", citations=[999])]
        with TemporaryDirectory() as temp:
            for replies, reason in ((bad_citation, "unseen"), ([action("shell", command="calc")], "unknown tool")):
                with self.subTest(reason=reason), patch("reproproof.workflow.run_case") as execute:
                    run = investigate(QUESTION, SOURCES, "local", Path(temp), respond=ScriptedModel(replies))
                    plan, trace, report = artifacts(run)
                    self.assertIn(reason, plan["stop_reason"])
                    self.assertIn("error", trace[-1]["result"])
                    self.assertEqual(run["subclaims"], [])
                    execute.assert_not_called()
                    self.assertIn("停止原因", report)

    def test_simulated_model_selects_real_execution_and_independent_verification(self):
        model = ScriptedModel(model_prefix() + [action("verify", case_id="C1"),
                                               action("report", reason="限定子实验已经独立核验，总问题仍需控制变量。")])
        with TemporaryDirectory() as temp:
            run = investigate(QUESTION, SOURCES, "local", Path(temp), cases=[EXAMPLES / "table/mean.json"], respond=model)
            plan, trace, report = artifacts(run)
            self.assertEqual(plan["model"], "test-double")
            self.assertEqual(run["subclaims"][0]["status"], "supported")
            self.assertTrue(run["subclaims"][0]["verification_recomputed"])
            self.assertEqual([row["action"] for row in trace][-3:], ["execute", "verify", "report"])
            self.assertIn('"checked_value": "2.2"', report)

    def test_model_cannot_finalize_unverified_execution_or_promote_its_metrics(self):
        model = ScriptedModel(model_prefix() + [action("report", reason="所有科学结论已证明")])
        with TemporaryDirectory() as temp:
            run = investigate(QUESTION, SOURCES, "local", Path(temp), cases=[EXAMPLES / "table/mean.json"], respond=model)
            plan, trace, report = artifacts(run)
            self.assertIn("cannot report before independent verification", plan["stop_reason"])
            self.assertEqual(run["subclaims"][0]["status"], "unverified")
            self.assertFalse(run["subclaims"][0]["verification_recomputed"])
            self.assertNotIn("metrics", run["subclaims"][0])
            self.assertNotIn('"checked_value"', report)
            self.assertIn("error", trace[-1]["result"])

    def test_real_execution_failure_retains_engine_audit_and_no_scientific_rejection(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            protocol_dir = root / "protocol"
            shutil.copytree(EXAMPLES / "table", protocol_dir)
            (protocol_dir / "measurements.csv").write_text(
                "material,run,conductivity\nA,1,not-a-number\n", encoding="utf-8")
            run = investigate(QUESTION, SOURCES, "offline", root / "runs", cases=[protocol_dir / "mean.json"])
            plan, trace, report = artifacts(run)
            claim = run["subclaims"][0]
            self.assertEqual(claim["status"], "blocked")
            self.assertFalse(claim["verification_recomputed"])
            bundle = Path(run["study_dir"]) / claim["bundle"]
            audit = json.loads((bundle / "trace.json").read_text(encoding="utf-8"))
            self.assertEqual(audit[-1]["event"], "run_blocked")
            self.assertIn("ValueError", audit[-1]["reason"])
            self.assertNotIn("metrics", claim)
            self.assertIn("blocked", report)
            self.assertIn("verify", [row["action"] for row in trace])


if __name__ == "__main__":
    unittest.main()
