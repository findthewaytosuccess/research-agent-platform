import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.intent import classify_intent
from reproproof.protocol_builder import draft_protocol
from reproproof.engine import run_case, replay
from reproproof.planner import PlanError


class Reply:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        self.messages = []

    def __call__(self, messages):
        self.messages = messages
        return copy.deepcopy(self.reply)


QUESTION = ("请运行 forward_euler 计算一阶衰减，y0=1，k=1，end_time=1，steps=100；"
            "metric=endpoint_absolute_error，absolute_tolerance=0.005。")


def ode_proposal():
    parameters = {"method": "forward_euler", "y0": 1, "k": 1, "end_time": 1, "steps": 100}
    claim = {"metric": "endpoint_absolute_error", "absolute_tolerance": 0.005}
    evidence = {}
    for group, fields in (("parameters", parameters), ("claim", claim)):
        for key in fields:
            evidence[f"{group}.{key}"] = {"source_id": "Q", "line": 1, "quote": QUESTION}
    return {"adapter": "ode_decay", "inputs": {}, "parameters": parameters,
            "claim": claim, "evidence": evidence, "missing": []}


class IntentTests(unittest.TestCase):
    def test_nonsearch_tasks_may_omit_query_without_losing_intent(self):
        for intent in ("experiment", "evidence_review", "clarify"):
            reply = {"intent": intent, "query": "", "reason": "用户没有要求检索。", "confidence": 0.95}
            result = classify_intent("不要检索，只比较已有证据", "local", respond=Reply(reply))
            self.assertEqual(result["intent"], intent)
            self.assertEqual(result["query"], "")

    def test_literature_request_uses_task_intent_not_discipline(self):
        for question in ("帮我调研XXX文献", "请帮我调研聚合物导热文献", "Survey papers about graph retrieval"):
            result = classify_intent(question)
            self.assertEqual(result["intent"], "literature_review")
            self.assertEqual(result["classification_mode"], "offline_rules")
            self.assertIsNone(result["model"])
        self.assertTrue(classify_intent("帮我调研聚合物导热文献")["query_translation_required"])

    def test_review_topic_separates_output_requests_and_keeps_scientific_qualifiers(self):
        for question, expected in [
            ("帮我调研 polymer composites thermal conductivity 的相关文献，比较研究方法、证据及仍需验证的问题。", "polymer composites thermal conductivity"),
            ("请帮我调研海冰厚度的相关论文，并总结证据缺口。", "海冰厚度"),
            ("Survey papers about wind power forecasting; compare methods and evidence", "wind power forecasting"),
            ("Find papers on wind power forecasting, compare methods, evidence and open questions.", "wind power forecasting"),
            ("检索二维材料的相关文献，比较室温和低温实验结果。", "二维材料，比较室温和低温实验结果"),
        ]:
            with self.subTest(question=question):
                self.assertEqual(classify_intent(question)["query"], expected)
        self.assertEqual(classify_intent("帮我调研文献，比较研究方法。")["intent"], "clarify")
        literal = "关于方法比较的研究"
        self.assertEqual(classify_intent("整理文献：" + literal)["query"], literal)

    def test_negative_literature_request_does_not_trigger_search(self):
        result = classify_intent("不要查文献，计算这个表的均值")
        self.assertEqual(result["intent"], "experiment")
        self.assertEqual(classify_intent("比较已有证据与假设")["intent"], "evidence_review")
        self.assertEqual(classify_intent("帮我调研文献")["intent"], "clarify")

    def test_negated_execution_routes_to_evidence_without_running(self):
        for question in ("不要执行，只比较已有证据", "不运行，仅比较两个实验方案", "不要实际执行实验，分析已有资料",
                         "Do not run experiments; only compare evidence", "Don't execute, just compare the evidence."):
            with self.subTest(question=question):
                self.assertEqual(classify_intent(question)["intent"], "evidence_review")
        self.assertEqual(classify_intent("不要执行，帮我调研论文")["intent"], "literature_review")
        self.assertEqual(classify_intent("不要执行")["intent"], "clarify")

    def test_structured_model_translation_and_uncertainty(self):
        reply = {"intent": "literature_review", "query": "thermal conductivity polymer composites",
                 "reason": "用户要求调研论文。", "confidence": 0.97}
        model = Reply(reply)
        result = classify_intent("调研聚合物导热论文", "local", respond=model)
        self.assertEqual(result["query"], reply["query"])
        self.assertEqual(result["model"], "test-double")
        self.assertFalse(result["query_translation_required"])
        reply["confidence"] = 0.3
        result = classify_intent("研究一下", "local", respond=Reply(reply))
        self.assertEqual(result["intent"], "clarify")

    def test_invalid_model_intent_confidence_and_language_rejected(self):
        base = {"intent": "literature_review", "query": "thermal conductivity", "reason": "调研", "confidence": 0.9}
        for key, value in (("intent", "shell"), ("confidence", True), ("confidence", float("nan")),
                           ("query", "导热率")):
            with self.subTest(key=key), self.assertRaises(PlanError):
                classify_intent("调研", "local", respond=Reply({**base, key: value}))


class ProtocolTests(unittest.TestCase):
    def test_offline_does_not_fabricate_protocol(self):
        with TemporaryDirectory() as temp:
            result = draft_protocol(QUESTION, [], dest=Path(temp))
            self.assertEqual(result["status"], "needs_evidence")
            self.assertIsNone(result["case_path"])
            self.assertIn("离线", result["missing"][0])
            self.assertTrue((Path(result["draft_dir"]) / "protocol-proposal.json").is_file())

    def test_model_drafted_ode_is_frozen_and_actually_executable(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            result = draft_protocol(QUESTION, [], "local", root, respond=Reply(ode_proposal()))
            self.assertEqual(result["status"], "ready")
            case = Path(result["case_path"])
            protocol = json.loads(case.read_text(encoding="utf-8"))
            self.assertEqual(protocol["mode"], "execute")
            self.assertIn("[Q:L1]", (case.parent / "source-frozen.md").read_text(encoding="utf-8"))
            run = run_case(case, root / "runs")
            verified = replay(Path(run["run_dir"]))
            self.assertEqual(verified["status"], "supported")
            self.assertTrue(verified["verification_recomputed"])
            self.assertEqual(verified["metrics"]["steps"], 100)

    def test_missing_or_fabricated_evidence_blocks_execution(self):
        variants = []
        missing = ode_proposal()
        missing["evidence"].pop("claim.absolute_tolerance")
        variants.append(missing)
        forged = ode_proposal()
        forged["evidence"]["parameters.steps"]["quote"] = "steps=1000"
        variants.append(forged)
        wrong_value = ode_proposal()
        wrong_value["parameters"]["steps"] = 1000
        variants.append(wrong_value)
        unseen = ode_proposal()
        unseen["evidence"]["parameters.steps"]["line"] = 2
        variants.append(unseen)
        unknown = ode_proposal()
        unknown["claim"]["absolute_tolerance"] = None
        variants.append(unknown)
        with TemporaryDirectory() as temp:
            for proposal in variants:
                result = draft_protocol(QUESTION, [], "local", Path(temp), respond=Reply(proposal))
                self.assertEqual(result["status"], "needs_evidence")
                self.assertIsNone(result["case_path"])
                self.assertTrue(result["missing"])
                self.assertFalse((Path(result["draft_dir"]) / "case.json").exists())

    def test_unknown_adapter_and_untrusted_paths_are_rejected(self):
        with TemporaryDirectory() as temp:
            proposal = ode_proposal()
            proposal["adapter"] = "subprocess"
            result = draft_protocol(QUESTION, [], "local", Path(temp), respond=Reply(proposal))
            self.assertEqual(result["status"], "needs_evidence")
            self.assertIn("未选择已注册", "".join(result["missing"]))
            proposal = ode_proposal()
            proposal["inputs"] = {"table": "../../secrets.csv"}
            proposal["evidence"]["inputs.table"] = {"source_id": "Q", "line": 1, "quote": QUESTION}
            result = draft_protocol(QUESTION, [], "local", Path(temp), respond=Reply(proposal))
            self.assertEqual(result["status"], "needs_evidence")
            self.assertIn("不能使用路径", "".join(result["missing"]))

    def test_source_ids_freeze_authorized_csv_bytes_only(self):
        question = "Calculate mean of conductivity where material=A; expected=2.2 absolute_tolerance=0.000001."
        source_text = "material,conductivity\nA,2.0\nA,2.2\nA,2.4\n"
        proposal = {"adapter": "table_summary", "inputs": {"table": "S1"},
                    "parameters": {"operation": "mean", "column": "conductivity", "where": {"material": "A"}},
                    "claim": {"expected": 2.2, "absolute_tolerance": 0.000001}, "missing": [], "evidence": {}}
        for key in ("parameters.operation", "parameters.column", "parameters.where.material", "claim.expected", "claim.absolute_tolerance"):
            proposal["evidence"][key] = {"source_id": "Q", "line": 1, "quote": question}
        proposal["evidence"]["inputs.table"] = {"source_id": "S1", "line": 1, "quote": "material,conductivity"}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "authorized.csv"
            source.write_text(source_text, encoding="utf-8")
            result = draft_protocol(question, [source], "local", root / "output", respond=Reply(proposal))
            self.assertEqual(result["status"], "ready")
            case_path = Path(result["case_path"])
            case = json.loads(case_path.read_text(encoding="utf-8"))
            self.assertEqual((case_path.parent / case["inputs"]["table"]).read_bytes(), source.read_bytes())
            self.assertNotIn(str(source), json.dumps(case))
            source.write_text("changed after draft", encoding="utf-8")
            run = run_case(case_path, root / "runs")
            self.assertEqual(run["status"], "supported")

    def test_remote_private_sources_are_not_sent(self):
        with TemporaryDirectory() as temp:
            source = Path(temp) / "private.md"
            source.write_text("private evidence", encoding="utf-8")
            with self.assertRaisesRegex(PlanError, "bundled examples only"):
                draft_protocol(QUESTION, [source], "deepseek", Path(temp) / "out")

    def test_schema_mismatch_and_explicit_gaps_remain_pending(self):
        proposal = ode_proposal()
        proposal["parameters"]["steps"] = -100
        proposal["evidence"]["parameters.steps"]["quote"] = "steps=-100"
        with TemporaryDirectory() as temp:
            result = draft_protocol(QUESTION.replace("steps=100", "steps=-100"), [], "local", Path(temp), respond=Reply(proposal))
            self.assertEqual(result["status"], "needs_evidence")
            proposal = ode_proposal()
            proposal["missing"] = ["研究者尚未确认初始条件。"]
            result = draft_protocol(QUESTION, [], "local", Path(temp), respond=Reply(proposal))
            self.assertIsNone(result["case_path"])
            self.assertIn("研究者尚未确认初始条件。", result["missing"])


if __name__ == "__main__":
    unittest.main()
