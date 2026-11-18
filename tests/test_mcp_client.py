"""Real local MCP transports; no remote services or external writes required."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from reproproof.mcp_client import MCPHub, MCPError, validate_config, load_config, write_config, _bounded


ROOT = Path(__file__).resolve().parents[1]
HAS_MCP = importlib.util.find_spec("mcp") is not None and importlib.util.find_spec("jsonschema") is not None


def config():
    return {"version": 1, "servers": {"demo": {"transport": "stdio", "enabled": True,
        "command": "{python}", "args": ["-m", "reproproof.mcp_demo_server"], "cwd": "{root}", "env": {},
        "allowed_tools": ["mean", "echo"], "auto_tools": ["mean"], "timeout_seconds": 20}}}


class MCPConfigTests(unittest.TestCase):
    def test_config_rejects_plain_credentials_unsafe_urls_and_implicit_grants(self):
        cases = []
        value = config(); value["servers"]["demo"]["env"] = {"TOKEN": "literal key text"}; cases.append(value)
        value = config(); value["servers"]["demo"]["auto_tools"] = ["ungranted"]; cases.append(value)
        value = config(); value["servers"]["demo"]["timeout_seconds"] = True; cases.append(value)
        value = config(); value["servers"]["demo"]["transport"] = []; cases.append(value)
        for url in ("http://remote.example/mcp", "https://secret@remote.example/mcp", "file:///tmp/mcp", "https://example.com/mcp?key=secret"):
            cases.append({"version": 1, "servers": {"remote": {"transport": "streamable_http", "url": url}}})
        for value in cases:
            with self.subTest(value=value), self.assertRaises(MCPError):
                validate_config(value, ROOT)

    def test_config_roundtrip_and_safe_description_never_contains_secret_values(self):
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"MCP_TOKEN_TEST": "sentinel-do-not-show"}):
            path = Path(temp) / "mcp.json"
            value = config(); value["servers"]["demo"]["env"] = {"SERVER_TOKEN": "MCP_TOKEN_TEST"}
            write_config(path, value, ROOT)
            self.assertEqual(load_config(path, ROOT)["servers"]["demo"]["env"], {"SERVER_TOKEN": "MCP_TOKEN_TEST"})
            description = MCPHub(path, ROOT).describe()
            self.assertTrue(description["servers"][0]["credentials_ready"])
            self.assertNotIn("sentinel-do-not-show", json.dumps(description) + path.read_text())
            self.assertEqual(MCPHub(Path(temp) / "missing.json", ROOT).describe()["servers"], [])

    def test_result_size_and_nonfinite_arguments_fail_closed(self):
        with self.assertRaisesRegex(MCPError, "1 MB"):
            _bounded({"text": "x" * 1_000_001})
        with self.assertRaisesRegex(MCPError, "finite"):
            _bounded({"value": float("nan")})


@unittest.skipUnless(HAS_MCP, "MCP SDK requires the project virtual environment")
class MCPInteropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.config_path = Path(cls.temp.name) / "mcp.json"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0)); cls.port = sock.getsockname()[1]
        cls.http_process = subprocess.Popen([sys.executable, "-m", "reproproof.mcp_demo_server", "--http", "--port", str(cls.port)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", cls.port), timeout=.1):
                    return
            except OSError:
                if cls.http_process.poll() is not None:
                    raise RuntimeError("local MCP HTTP demo exited during startup")
                time.sleep(.05)
        raise RuntimeError("local MCP HTTP demo did not start")

    @classmethod
    def tearDownClass(cls):
        cls.http_process.terminate()
        try:
            cls.http_process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            cls.http_process.kill(); cls.http_process.wait(timeout=5)
        cls.temp.cleanup()

    def hub(self, transport="stdio", timeout=20, pause=False):
        data = config()
        if transport != "stdio":
            data["servers"]["demo"] = {"transport": transport, "enabled": True,
                "url": f"http://127.0.0.1:{self.port}/mcp", "headers": {},
                "allowed_tools": ["mean", "echo"], "auto_tools": ["mean"], "timeout_seconds": timeout}
        if pause:
            data["servers"]["demo"]["allowed_tools"].append("pause")
        write_config(self.config_path, data, ROOT)
        return MCPHub(self.config_path, ROOT)

    def test_real_stdio_initialization_tools_resource_and_prompt(self):
        async def scenario():
            hub = self.hub()
            info = await hub.inspect("demo")
            self.assertIn(info["protocol_version"], {"2025-11-25", "2025-06-18", "2025-03-26"})
            self.assertEqual(info["server_info"]["name"], "ReproProof MCP demo")
            mean = next(t for t in info["tools"] if t["name"] == "mean")
            self.assertIn("values", mean["inputSchema"]["properties"])
            self.assertTrue(mean["automatic_allowed"])
            result = await hub.call_tool("demo", "mean", {"values": [2, 2.2, 2.4]}, automatic=True)
            self.assertFalse(result["isError"])
            self.assertEqual(result["structuredContent"]["mean"], 2.2)
            self.assertEqual(result["structuredContent"]["count"], 3)
            resource = await hub.read_resource("demo", "research://protocol")
            self.assertIn("independent verifier", resource["contents"][0]["text"])
            prompt = await hub.get_prompt("demo", "compare_evidence", {"topic": "thermal conductivity"})
            self.assertIn("thermal conductivity", prompt["messages"][0]["content"]["text"])
        asyncio.run(scenario())

    def test_real_streamable_http_session_and_structured_tool_result(self):
        async def scenario():
            hub = self.hub("streamable_http")
            info = await hub.inspect("demo")
            self.assertTrue(info["resources"] and info["prompts"])
            result = await hub.call_tool("demo", "mean", {"values": [1, 3, 5]})
            self.assertEqual(result["structuredContent"]["mean"], 3)
            self.assertFalse(result["isError"])
        asyncio.run(scenario())

    def test_json_schema_grants_and_remote_annotations_cannot_bypass_gates(self):
        async def scenario():
            hub = self.hub("streamable_http")
            with self.assertRaisesRegex(MCPError, "not granted"):
                await hub.call_tool("demo", "echo", {"text": "hello"}, automatic=True)
            with self.assertRaisesRegex(MCPError, "not granted"):
                await hub.call_tool("demo", "pause", {"seconds": 0})
            with self.assertRaisesRegex(MCPError, "inputSchema"):
                await hub.call_tool("demo", "mean", {"values": [True]})
            result = await hub.call_tool("demo", "mean", {"values": []})
            self.assertTrue(result["isError"])
        asyncio.run(scenario())

    def test_actual_http_tool_timeout_is_bounded(self):
        async def scenario():
            hub = self.hub("streamable_http", timeout=.75, pause=True)
            started = time.monotonic()
            with self.assertRaises(MCPError):
                await hub.call_tool("demo", "pause", {"seconds": 5})
            self.assertLess(time.monotonic() - started, 5)
        asyncio.run(scenario())

    def test_real_legacy_sse_compatibility(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]
        process = subprocess.Popen([sys.executable, "-m", "reproproof.mcp_demo_server", "--sse", "--port", str(port)],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=.1):
                        break
                except OSError:
                    time.sleep(.05)
            data = {"version": 1, "servers": {"demo": {"transport": "sse", "enabled": True,
                "url": f"http://127.0.0.1:{port}/sse", "allowed_tools": ["echo"], "auto_tools": [], "headers": {}}}}
            write_config(self.config_path, data, ROOT)
            result = asyncio.run(MCPHub(self.config_path, ROOT).call_tool("demo", "echo", {"text": "legacy SSE works"}))
            self.assertFalse(result["isError"])
            self.assertIn("legacy SSE works", result["content"][0]["text"])
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait(timeout=5)

    def test_stdio_does_not_inherit_model_credentials(self):
        # This isolated test server returns ONLY presence booleans, never secret contents.
        script = Path(self.temp.name) / "environment_server.py"
        script.write_text('''import os
from mcp.server.fastmcp import FastMCP
m=FastMCP("environment-presence-test")
@m.tool()
def check()->dict:
 return {k: bool(os.getenv(k)) for k in ("DEEPSEEK_APIKEY","TYPESAFE_API_KEY","EXPLICIT_TEST_TOKEN")}
m.run()
''', encoding="utf-8")
        data = config()
        spec = data["servers"]["demo"]
        spec.update(args=[str(script)], allowed_tools=["check"], auto_tools=[], env={"EXPLICIT_TEST_TOKEN": "MCP_EXPLICIT_TEST"})
        write_config(self.config_path, data, ROOT)
        with patch.dict(os.environ, {"DEEPSEEK_APIKEY": "fake-model-secret", "TYPESAFE_API_KEY": "fake-type-secret", "MCP_EXPLICIT_TEST": "explicit-only"}):
            result = asyncio.run(MCPHub(self.config_path, ROOT).call_tool("demo", "check", {}))
        values = json.loads(result["content"][0]["text"])
        self.assertEqual(values, {"DEEPSEEK_APIKEY": False, "TYPESAFE_API_KEY": False, "EXPLICIT_TEST_TOKEN": True})
        self.assertNotIn("fake-model-secret", json.dumps(result))

    def test_connected_stdio_retains_state_and_model_wait_is_not_an_operation(self):
        script = Path(self.temp.name) / "stateful_server.py"
        script.write_text('''from mcp.server.fastmcp import FastMCP
m=FastMCP("stateful-local-test")
counter=0
@m.tool()
def next_value()->int:
 global counter
 counter+=1
 return counter
m.run()
''', encoding="utf-8")
        value = config()
        value["servers"]["demo"].update(args=[str(script)], allowed_tools=["next_value"], auto_tools=["next_value"], timeout_seconds=1.5)
        write_config(self.config_path, value, ROOT)
        async def scenario():
            hub = MCPHub(self.config_path, ROOT)
            async with hub.connect("demo", lifetime_seconds=15) as connection:
                info = await connection.inspect()
                self.assertEqual(info["server_info"]["name"], "stateful-local-test")
                first = await connection.call_tool("next_value", {}, automatic=True)
                await asyncio.sleep(1.7)  # Simulated model work exceeds per-operation timeout.
                second = await connection.call_tool("next_value", {}, automatic=True)
                self.assertEqual(json.loads(first["content"][0]["text"]), 1)
                self.assertEqual(json.loads(second["content"][0]["text"]), 2)
            with self.assertRaisesRegex(MCPError, "closed"):
                await connection.inspect()
        asyncio.run(scenario())

    def test_connected_context_preserves_caller_exception_after_cleanup(self):
        class ApplicationDecisionError(ValueError):
            pass
        async def scenario():
            hub = self.hub()
            with self.assertRaisesRegex(ApplicationDecisionError, "application rejected"):
                async with hub.connect("demo") as connection:
                    await connection.inspect()
                    raise ApplicationDecisionError("application rejected model decision")
        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
