"""Actual MCP stdio transport and demo tools; model decisions are explicit doubles."""
import copy
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from reproproof.mcp_workflow import use_mcp
from reproproof.planner import PlanError


ROOT = Path(__file__).resolve().parents[1]
HAS_MCP = importlib.util.find_spec("mcp") is not None


class ScriptedDecisions:
    """This generates no model traffic; only the selected MCP tool really runs."""
    def __init__(self, replies):
        self.replies = list(replies)
        self.messages = []
        self.calls = []

    def __call__(self, messages):
        self.messages.append(copy.deepcopy(messages))
        self.calls.append({"model": "test-double", "elapsed_seconds": 0.0, "usage": None})
        return copy.deepcopy(self.replies[len(self.calls) - 1])


def call(tool="mean", arguments=None):
    return {"action": "call", "server": "demo", "tool": tool,
            "arguments": {"values": [2.0, 2.2, 2.4]} if arguments is None else arguments,
            "reason": "计算用户给出的三个数值；结果仅作工具观察。"}


def finish(handled=True):
    return {"action": "finish", "handled": handled,
            "answer": "工具返回均值2.2；这是外部工具观察，尚未独立科学核验。" if handled else "这些工具尚未完成研究问题。"}


def setup_files(root, auto_tools=None):
    config = root / "mcp.servers.json"
    config.write_text(json.dumps({"version": 1, "servers": {"demo": {
        "transport": "stdio", "command": "{python}", "args": ["-m", "reproproof.mcp_demo_server"],
        "cwd": str(ROOT), "env": {}, "enabled": True, "timeout_seconds": 20,
        "allowed_tools": ["mean", "echo"], "auto_tools": ["mean"] if auto_tools is None else auto_tools,
    }}}, ensure_ascii=False), encoding="utf-8")
    output = root / "study"
    output.mkdir()
    return config, output


def events(output):
    return json.loads((output / "mcp-results.json").read_text(encoding="utf-8"))


@unittest.skipUnless(HAS_MCP, "MCP integration tests require the project virtual environment")
class MCPWorkflowTests(unittest.TestCase):
    def test_model_double_selects_real_stdio_mean_and_records_full_observation(self):
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp))
            responder = ScriptedDecisions([call(), finish()])
            progress = []
            result = use_mcp("计算2.0、2.2、2.4的均值", config, ["demo"], "local", output,
                             respond=responder, progress=progress.append)
            self.assertTrue(result["handled"])
            self.assertEqual(result["scientific_status"], "pending_verification")
            self.assertEqual(result["model"], "test-double")
            recorded = events(output)
            inspected = next(e for e in recorded if e["event"] == "server_inspected")
            self.assertTrue(inspected["protocol_version"])
            self.assertEqual(inspected["automatic_tools"], ["mean"])
            invoked = [e for e in recorded if e["event"] == "tool_called"]
            self.assertEqual(len(invoked), 1)
            tool = invoked[0]
            self.assertFalse(tool["verification_recomputed"])
            self.assertFalse(tool["result"]["isError"])
            self.assertAlmostEqual(tool["result"]["structuredContent"]["mean"], 2.2)
            self.assertEqual(tool["result"]["structuredContent"]["count"], 3)
            self.assertEqual(tool["arguments"], {"values": [2.0, 2.2, 2.4]})
            self.assertEqual(recorded[-1]["event"], "finished")
            self.assertEqual(progress, recorded)
            self.assertEqual(json.loads((output / "mcp-summary.json").read_text(encoding="utf-8"))["handled"], True)
            prompt = json.loads(responder.messages[0][1]["content"])
            self.assertEqual([tool["name"] for tool in prompt["tools"]], ["mean"])
            observed = json.loads(responder.messages[1][-1]["content"])["tool_result"]
            self.assertAlmostEqual(observed["structuredContent"]["mean"], 2.2)

    def test_model_cannot_select_manual_only_tool_and_rejection_is_audited(self):
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp))
            responder = ScriptedDecisions([call("echo", {"text": "do not run"})])
            with patch("reproproof.mcp_client.MCPHub.call_tool", new_callable=AsyncMock) as invoke:
                with self.assertRaisesRegex(PlanError, "allow-list"):
                    use_mcp("调用工具", config, ["demo"], "local", output, respond=responder)
                invoke.assert_not_called()
            recorded = events(output)
            self.assertEqual(recorded[-1]["event"], "decision_rejected")
            self.assertFalse(any(e["event"] == "tool_called" for e in recorded))
            self.assertFalse((output / "mcp-summary.json").exists())

    def test_handled_true_without_call_is_rejected_and_audited(self):
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp))
            with self.assertRaisesRegex(PlanError, "successful tool observation"):
                use_mcp("计算均值", config, ["demo"], "local", output,
                        respond=ScriptedDecisions([finish()]))
            self.assertEqual(events(output)[-1]["event"], "decision_rejected")
            self.assertFalse((output / "mcp-summary.json").exists())

    def test_actual_schema_failure_is_audited_not_a_success(self):
        from reproproof.mcp_client import MCPError
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp))
            with self.assertRaises(MCPError):
                use_mcp("计算均值", config, ["demo"], "local", output,
                        respond=ScriptedDecisions([call(arguments={"values": ["not-a-number"]})]))
            recorded = events(output)
            self.assertEqual(recorded[-1]["event"], "tool_failed")
            self.assertFalse(any(e["event"] == "tool_called" for e in recorded))
            self.assertFalse((output / "mcp-summary.json").exists())

    def test_actual_tool_error_cannot_be_promoted_to_completed(self):
        # The list shape is valid JSON Schema; the server rejects an empty sample.
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp))
            with self.assertRaisesRegex(PlanError, "successful tool observation"):
                use_mcp("计算均值", config, ["demo"], "local", output,
                        respond=ScriptedDecisions([call(arguments={"values": []}), finish()]))
            recorded = events(output)
            invoked = next(e for e in recorded if e["event"] == "tool_called")
            self.assertTrue(invoked["result"]["isError"])
            self.assertFalse(invoked["verification_recomputed"])
            self.assertEqual(recorded[-1]["event"], "decision_rejected")

    def test_budget_stops_before_second_actual_call(self):
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp))
            result = use_mcp("计算均值", config, ["demo"], "local", output, max_calls=1,
                             respond=ScriptedDecisions([call(), call()]))
            self.assertFalse(result["handled"])
            self.assertIn("预算", result["reason"])
            recorded = events(output)
            self.assertEqual(sum(e["event"] == "tool_called" for e in recorded), 1)
            self.assertEqual(recorded[-1]["event"], "budget_exhausted")

    def test_no_automatic_grants_do_not_invoke_model_or_tools(self):
        with TemporaryDirectory() as temp:
            config, output = setup_files(Path(temp), auto_tools=[])
            responder = ScriptedDecisions([])
            result = use_mcp("计算均值", config, ["demo"], "local", output, respond=responder)
            self.assertFalse(result["handled"])
            self.assertEqual(responder.calls, [])
            self.assertFalse(any(e["event"] == "tool_called" for e in events(output)))

    def test_graph_runs_real_mcp_observation_without_claiming_independent_verification(self):
        from reproproof.agent import run_agent
        with TemporaryDirectory() as temp:
            root = Path(temp)
            config, _ = setup_files(root)
            responder = ScriptedDecisions([call(), finish()])
            intent = {"intent": "experiment", "query": "mean", "reason": "test-double", "confidence": 0.9}
            with patch("reproproof.intent.route_intent", return_value=intent), \
                    patch("reproproof.mcp_workflow.live_client", return_value=("test-double", responder)):
                result = run_agent("计算2.0、2.2、2.4的均值", root / "runs", provider="local",
                                   network=False, embedding="lexical", mcp_config=config, mcp_servers=["demo"])
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["scientific_status"], "pending_verification")
            self.assertEqual(result["subclaims"], [])
            self.assertTrue(result["mcp"]["handled"])
            report = Path(result["report"]).read_text(encoding="utf-8")
            self.assertIn("未经过本项目独立科学核验", report)
            trace = json.loads((Path(result["study_dir"]) / "graph-trace.json").read_text(encoding="utf-8"))
            self.assertTrue(any(e["node"] == "mcp_tools" and e["status"] == "tool_called" for e in trace))
            self.assertFalse(any(e["node"] == "execute" for e in trace))


if __name__ == "__main__":
    unittest.main()
