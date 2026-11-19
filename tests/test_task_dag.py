"""Plan-only V1 acceptance. External models are test doubles."""
import copy
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import importlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

import start
from reproproof import task_plan
from reproproof.task_dag import KINDS, TaskPlanError, normalize_question, validate_draft, topological_sort


ROOT = Path(__file__).resolve().parents[1]
C, S, E, D, X, V, P, R, OTHER = KINDS
SUMMARY_FIELDS = {"plan_id", "mode", "status", "execution_allowed", "provider", "task_count",
                  "topological_order", "output_dir", "plan_json", "plan_markdown"}
PLAN_FIELDS = {"schema_version", "plan_id", "question", "mode", "status", "execution_allowed",
               "generator", "tasks", "open_questions", "topological_order", "created_at"}


def node(identifier="T1", kind=OTHER, parents=()):
    return {"id": identifier, "kind": kind, "title": "计划步骤", "description": "安排未来工作",
            "depends_on": list(parents), "expected_outputs": ["草案"]}


def draft(*tasks, questions=()):
    return {"tasks": list(tasks), "open_questions": list(questions)}


def chain(*kinds):
    return [(f"T{i}", kind, [f"T{i-1}"] if i > 1 else []) for i, kind in enumerate(kinds, 1)]


class DraftTests(unittest.TestCase):
    def reject(self, data, code="DRAFT_INVALID"):
        with self.assertRaises(TaskPlanError) as exc:
            validate_draft(data)
        self.assertEqual(exc.exception.code, code)

    def test_ac02_counts(self):
        for n in (0, 1, 12, 13):
            with self.subTest(n=n):
                data = draft(*(node(f"T{i+1}") for i in range(n)))
                if n in (0, 13):
                    self.reject(data)
                else:
                    self.assertEqual(len(validate_draft(data)["tasks"]), n)

    def test_ac03_schema(self):
        for value in (None, [], True, {"tasks": []}, dict(draft(node()), extra=True)):
            self.reject(value)
        self.reject(draft(node(), node()))
        for field in node():
            item = node()
            del item[field]
            self.reject(draft(item))
        for key, value in (("id", "T01"), ("id", "T0"), ("id", "T13"), ("id", " T1"), ("id", True),
                           ("kind", []), ("kind", " Other"), ("kind", "unknown"), ("depends_on", {}),
                           ("depends_on", [" T1"]), ("depends_on", [False]), ("expected_outputs", "text")):
            self.reject(draft({**node(), key: value}))

    def test_ac04_dependencies_and_cycles(self):
        for graph in ([node(parents=["T2"])], [node(), node("T2", parents=["T1", "T1"])],
                      [node(parents=["T1"])], [node(parents=["T2"]), node("T2", parents=["T1"])],
                      [node(parents=["T2"]), node("T2", parents=["T3"]), node("T3", parents=["T1"])]):
            self.reject(draft(*graph), "DAG_INVALID")

    def test_ac05_stable_topology_and_detached_copy(self):
        data = draft(node("T3", parents=["T1"]), node("T1"), node("T2"), node("T12", parents=["T3", "T2"]))
        original = copy.deepcopy(data)
        checked = validate_draft(data)
        self.assertEqual(checked, original)
        self.assertEqual(topological_sort(checked["tasks"]), ["T1", "T3", "T2", "T12"])
        checked["tasks"][0]["depends_on"].clear()
        checked["tasks"][1]["expected_outputs"].append("extra")
        self.assertEqual(data, original)

    def test_ac06_text_and_collection_bounds(self):
        for key, maximum in (("title", 120), ("description", 500), ("expected_outputs", 140), ("open_questions", 250)):
            for value in [" 字 ", " " + "字"*maximum + " ", "字"*(maximum+1), "", " \n ", None, True, 8, {"x":[]}, [["nested"]]]:
                with self.subTest(field=key, size=len(str(value))):
                    data = draft(node())
                    if key == "open_questions":
                        data[key] = [value]
                    else:
                        data["tasks"][0][key] = [value] if key == "expected_outputs" else value
                    if isinstance(value, str) and 1 <= len(value.strip()) <= maximum:
                        checked = validate_draft(data)
                        result = checked[key][0] if key == "open_questions" else checked["tasks"][0][key]
                        self.assertEqual(result, [value.strip()] if key == "expected_outputs" else value.strip())
                    else:
                        self.reject(data)
        for count in (0, 5, 6):
            data = draft({**node(), "expected_outputs": ["x"]*count})
            if count == 5:
                validate_draft(data)
            else:
                self.reject(data)
        validate_draft(draft(node(), questions=["q"]*8))
        self.reject(draft(node(), questions=["q"]*9))
        self.assertEqual(normalize_question(" " + "字"*1600 + "\n"), "字"*1600)
        for value in ("", " "*4, "x"*1601, None, True, []):
            with self.assertRaisesRegex(TaskPlanError, "INPUT_INVALID"):
                normalize_question(value)

    def test_ac08_forged_metadata_and_results(self):
        for key in ("execution_allowed", "approval_required", "status", "provider", "plan_id", "created_at",
                    "tool_calls", "command", "url", "code", "completed", "executed", "verified", "receipt"):
            self.reject({**draft(node()), key: True})
            self.reject(draft({**node(), key: True}))
        validate_draft(draft({**node(), "description": "Later check whether the result is verified."}))


class PlanTaskTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "plans" / "new"

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT/"start.py"), "plan-task", *map(str, args)],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=15)

    def test_ac01_ac17_business_cli(self):
        parallel = [("T1", S, []), ("T2", E, ["T1"]), ("T3", V, []), ("T4", R, ["T2", "T3"])]
        cases = [
            ("G1", "调研图神经网络在车间调度中的应用，并整理报告", chain(S, E, R)),
            ("G2", "阅读我提供的论文，整理报告，不检索新文献", chain(E, R)),
            ("G3", "设计材料导热率对比实验，不运行实验", chain(D)),
            ("G4", "规划运行材料导热率对比实验，独立核验结果，绘图并整理报告；本次只生成计划", chain(D, X, V, P, R)),
            ("G5", "核验已有CSV的数据，绘图并整理报告，不安排新实验", chain(V, P, R)),
            ("G6", "调研相关论文，同时核验已有CSV，最后整理报告", parallel),
            ("G7", "帮我做科研", chain(C)), ("G8", " \n  ", None),
            ("G1b", "查找论文讨论湖泊生态，撰写总结", chain(S, E, R)),
            ("G5b", "复核已有降雨观测，可视化并写报告，不需要实验", chain(V, P, R)),
            ("design", "设计可复现实验", chain(D)), ("plan", "规划复现实验", chain(D)),
            ("execute", "复现实验", chain(D, X, V)),
            ("contradiction", "不设计实验，必须制定实验方案", chain(C)),
            ("scope", "规划运行对照实验；暂时不要执行", chain(D, X, V)),
            ("narrow", "整理已有论文，不设计实验，不需要实验", chain(E)),
        ]
        for label, question, expected in cases:
            with self.subTest(label=label):
                out = self.root / label
                p = self.cli("--question", question, "--out", out)
                if expected is None:
                    self.assertEqual(p.returncode, 2)
                    self.assertEqual(p.stdout, "")
                    self.assertIn("INPUT_INVALID", p.stderr)
                    self.assertFalse(out.exists())
                    continue
                self.assertEqual(p.returncode, 0, p.stderr)
                summary = json.loads(p.stdout)
                self.assertEqual(summary.keys(), SUMMARY_FIELDS)
                plan = self.check_outputs(summary)
                self.assertEqual([(t["id"], t["kind"], t["depends_on"]) for t in plan["tasks"]], expected)
                self.assertEqual(plan["status"], "needs_clarification" if expected == chain(C) else "proposed")
                self.assertTrue(plan["open_questions"])

    def check_outputs(self, summary):
        out = Path(summary["output_dir"])
        self.assertTrue(out.is_absolute())
        self.assertEqual({p.name for p in out.iterdir()}, {"plan.md", "plan.json"})
        self.assertEqual(Path(summary["plan_json"]), out/"plan.json")
        self.assertEqual(Path(summary["plan_markdown"]), out/"plan.md")
        plan = json.loads((out/"plan.json").read_text(encoding="utf-8"))
        self.assertEqual(plan.keys(), PLAN_FIELDS)
        self.assertIs(type(plan["schema_version"]), int)
        self.assertEqual(plan["schema_version"], 1)
        self.assertEqual(plan["mode"], "plan_only")
        self.assertIs(plan["execution_allowed"], False)
        self.assertEqual(plan["generator"].keys(), {"model", "provider", "strategy"})
        for t in plan["tasks"]:
            self.assertEqual(t.keys(), node().keys() | {"approval_required"})
            self.assertIs(t["approval_required"], t["kind"] == X)
        self.assertEqual(summary["provider"], plan["generator"]["provider"])
        self.assertEqual(summary["task_count"], len(plan["tasks"]))
        for key in ("plan_id", "mode", "status", "execution_allowed", "topological_order"):
            self.assertEqual(summary[key], plan[key])
        self.assertEqual(UUID(plan["plan_id"]).version, 4)
        self.assertEqual(datetime.fromisoformat(plan["created_at"].replace("Z", "+00:00")).utcoffset(), timedelta(0))
        return plan

    def test_ac07_ac09_derived_fields(self):
        for i, (kinds, questions, status) in enumerate([
                ([C, C], [], None), ([C, C], ["Which?"], "needs_clarification"),
                ([C, X], ["Which?"], "proposed"), (list(KINDS), [], "proposed")]):
            raw = draft(*(node(f"T{n}", kind) for n, kind in enumerate(kinds, 1)), questions=questions)
            out = self.root/str(i)
            with patch("reproproof.planner.live_client", return_value=("unit", Mock(return_value=raw))):
                if status is None:
                    with self.assertRaisesRegex(TaskPlanError, "DRAFT_INVALID"):
                        task_plan.plan_task("goal", out, provider="local")
                    self.assertFalse(out.exists())
                else:
                    plan = self.check_outputs(task_plan.plan_task("goal", out, provider="local"))
                    self.assertEqual(plan["status"], status)

    def test_ac10_import_help_and_determinism(self):
        with patch.dict(os.environ, {}, clear=True), patch("reproproof.planner.live_client") as factory:
            importlib.reload(task_plan)
            with patch.object(sys, "argv", ["start.py", "plan-task", "--help"]), redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as help_exit:
                    start.main()
            self.assertEqual(help_exit.exception.code, 0)
            first, second = [self.check_outputs(task_plan.plan_task("设计实验", self.root/s, allow_remote=True))
                             for s in ("first", "second")]
            factory.assert_not_called()
        self.assertNotEqual(first["plan_id"], second["plan_id"])
        for key in ("plan_id", "created_at"):
            del first[key], second[key]
        self.assertEqual(first, second)
        self.assertEqual(first["generator"], {"provider":"offline", "model":None, "strategy":"fixed_offline_template"})

    def test_ac11_ac12_ac17_client_and_no_research_side_effects(self):
        for provider, allow in (("offline", True), ("local", False), ("local", True), ("deepseek", True)):
            with self.subTest(provider=provider, allow=allow), ExitStack() as stack:
                forbidden = [stack.enter_context(patch(name, side_effect=AssertionError("unexpected research call")))
                             for name in ("reproproof.agent.run_agent", "reproproof.papers.discover_papers",
                                          "reproproof.paper_input.resolve_reference", "reproproof.mcp_client.MCPHub.call_tool",
                                          "reproproof.workflow.Workflow.dispatch", "reproproof.reproduction_runner.run_recipe",
                                          "reproproof.figures.create_plot", "socket.socket.connect",
                                          "urllib.request.OpenerDirector.open", "subprocess.Popen", "os.system",
                                          "builtins.input")]
                respond = Mock(return_value=draft(node("T8")))
                factory = stack.enter_context(patch("reproproof.planner.live_client", return_value=("unit-model", respond)))
                out = self.root / (provider + str(allow))
                plan = self.check_outputs(task_plan.plan_task("  阅读论文\n", out, provider=provider, allow_remote=allow))
                if provider == "offline":
                    factory.assert_not_called()
                else:
                    factory.assert_called_once_with(provider, max_tokens=4096, timeout_seconds=35, audit_path=None)
                    respond.assert_called_once()
                    messages, = respond.call_args.args
                    self.assertEqual([m["role"] for m in messages], ["system", "user"])
                    self.assertEqual(messages[1]["content"], "阅读论文")
                    self.assertEqual(plan["generator"], {"provider":provider,"model":"unit-model","strategy":"llm_json"})
                for boundary in forbidden:
                    boundary.assert_not_called()

    def test_ac12_preflight_order(self):
        self.out.mkdir(parents=True)
        with patch("reproproof.planner.live_client") as factory:
            for question, allow, code in ((" ", False, "INPUT_INVALID"), ("goal", False, "REMOTE_NOT_ALLOWED"),
                                          ("goal", True, "OUTPUT_EXISTS")):
                with self.assertRaisesRegex(TaskPlanError, code):
                    task_plan.plan_task(question, self.out, provider="deepseek", allow_remote=allow)
            factory.assert_not_called()
        self.assertEqual(list(self.out.iterdir()), [])

    def test_ac13_transport_failures_using_existing_json_client(self):
        # Exercise live_client's actual decoder and byte budget with a fake transport.
        from reproproof.planner import MAX_RESPONSE_BYTES
        for payload in (b"not-json", b"x"*(MAX_RESPONSE_BYTES+1),
                        b'{"choices":[{"message":{"content":"{}"},"finish_reason":"length"}]}',
                        b'{"choices":[{"message":{"content":"not-json"},"finish_reason":"stop"}]}'):
            transport = Mock()
            response = io.BytesIO(payload)
            transport.open.return_value = response
            with patch.dict(os.environ, {"LOCAL_MODEL_NAME":"fixture", "LOCAL_BASE_URL":"http://127.0.0.1:8000/v1"}), \
                 patch("urllib.request.build_opener", return_value=transport), \
                 self.assertRaisesRegex(TaskPlanError, "MODEL_FAILED"):
                task_plan.plan_task("报告", self.out, provider="local")
            transport.open.assert_called_once()
            self.assertEqual(transport.open.call_args.kwargs["timeout"], 35)
            self.assertFalse(self.out.exists())

    def test_ac13_ac16_errors_are_bounded_and_private(self):
        secret = "private question sentinel 987"
        for code, failure, response in [
                ("MODEL_UNAVAILABLE", RuntimeError(secret), None),
                ("MODEL_FAILED", None, TimeoutError(secret)),
                ("MODEL_FAILED", None, ValueError("invalid JSON "+secret)),
                ("MODEL_FAILED", None, ValueError("truncated "+secret)),
                ("MODEL_FAILED", None, ValueError("over byte limit "+secret)),
                ("DRAFT_INVALID", None, {"executed": secret}),
                ("DAG_INVALID", None, draft(node(parents=["T2"])))]:
            with self.subTest(code=code):
                respond = Mock(side_effect=response if isinstance(response, Exception) else None, return_value=response)
                with patch("reproproof.planner.live_client", return_value=("unit",respond), side_effect=failure) as factory, \
                     patch.object(sys, "argv", ["start.py","plan-task","--question",secret,"--out",str(self.out),"--provider","local"]), \
                     redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
                    self.assertEqual(start.main(), 2)
                self.assertIn(code, stderr.getvalue())
                self.assertLessEqual(len(stderr.getvalue()), 300)
                self.assertNotIn(secret, stderr.getvalue())
                self.assertEqual(stdout.getvalue(), "")
                self.assertEqual(factory.call_count, 1)
                self.assertEqual(respond.call_count, 0 if failure else 1)
                self.assertFalse(self.out.exists())

    def test_ac14_file_directory_and_competing_creator(self):
        file = self.root/"file"
        file.write_bytes(b"old bytes")
        empty = self.root/"empty"
        empty.mkdir()
        with patch("reproproof.planner.live_client") as factory:
            for target in (file, empty):
                with self.assertRaisesRegex(TaskPlanError, "OUTPUT_EXISTS"):
                    task_plan.plan_task("设计实验", target, provider="local")
            factory.assert_not_called()
        self.assertEqual(file.read_bytes(), b"old bytes")
        self.assertEqual(list(empty.iterdir()), [])
        def rival(_):
            self.out.mkdir(parents=True)
            (self.out/"plan.md").write_bytes(b"rival")
            return draft(node())
        with patch("reproproof.planner.live_client", return_value=("unit", rival)):
            with self.assertRaisesRegex(TaskPlanError, "OUTPUT_EXISTS"):
                task_plan.plan_task("设计实验", self.out, provider="local")
        self.assertEqual((self.out/"plan.md").read_bytes(), b"rival")
        self.assertFalse((self.out/"plan.json").exists())

    def test_ac14_symlink_and_dangling_link(self):
        real = self.root/"original"
        real.mkdir()
        for name, target in (("valid", real), ("dangling", self.root/"absent")):
            link = self.root/name
            try:
                link.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Platform lacks symlink creation permission")
            with patch("reproproof.planner.live_client") as factory, self.assertRaisesRegex(TaskPlanError, "OUTPUT_EXISTS"):
                task_plan.plan_task("goal", link, provider="local")
            factory.assert_not_called()
            self.assertTrue(link.is_symlink())
        self.assertEqual(list(real.iterdir()), [])

    def test_ac15_rollback_only_owned_files(self):
        publish_name = "rename" if os.name == "nt" else "link"
        publish = getattr(os, publish_name)
        def fail_second(temp, target):
            if target.name == "plan.md":
                (target.parent/"foreign").write_bytes(b"survive")
                raise OSError("injected failure")
            publish(temp, target)
        with patch.object(task_plan.os, publish_name, side_effect=fail_second):
            with self.assertRaisesRegex(TaskPlanError, "OUTPUT_IO_ERROR"):
                task_plan.plan_task("报告", self.out)
        self.assertEqual([p.name for p in self.out.iterdir()], ["foreign"])
        self.assertEqual((self.out/"foreign").read_bytes(), b"survive")

    def test_ac15_io_errors_and_failure_before_publication(self):
        parent = self.root/"not-a-directory"
        parent.write_bytes(b"existing")
        with self.assertRaisesRegex(TaskPlanError, "OUTPUT_IO_ERROR"):
            task_plan.plan_task("报告", parent/"new")
        self.assertEqual(parent.read_bytes(), b"existing")
        with patch.object(task_plan, "render_markdown", side_effect=ValueError("untrusted")), \
             self.assertRaisesRegex(TaskPlanError, "OUTPUT_IO_ERROR"):
            task_plan.plan_task("报告", self.out)
        self.assertFalse(self.out.parent.exists())
        with patch.object(task_plan, "_write_file", side_effect=OSError("injected")), \
             self.assertRaisesRegex(TaskPlanError, "OUTPUT_IO_ERROR"):
            task_plan.plan_task("报告", self.out)
        self.assertFalse(self.out.exists())

    def test_ac15_ac16_markdown_literal_fields_and_order(self):
        text = "<script>demo()</script>\n# forged\n~~~~~~\n| a | b |\n" + chr(96)*3 + "\n[link](https://example.invalid)"
        raw = draft({**node("T3", parents=["T1"]), "title":text, "description":text, "expected_outputs":[text]},
                    node("T1"), node("T2"))
        with patch("reproproof.planner.live_client", return_value=("unit", Mock(return_value=raw))):
            summary = task_plan.plan_task(text, self.out, provider="local")
        plan = self.check_outputs(summary)
        md = (self.out/"plan.md").read_text(encoding="utf-8")
        self.assertEqual(md.count("~~~~~~~\n"+text+"\n~~~~~~~"), 4)
        self.assertEqual(plan["topological_order"], ["T1","T3","T2"])
        self.assertEqual([t["id"] for t in plan["tasks"]], ["T3","T1","T2"])
        self.assertLess(md.index("### T1 "), md.index("### T3 "))
        for word in (plan["plan_id"], "local / llm_json", "proposed", "T1 → T3 → T2", "没有列出额外问题"):
            self.assertIn(word, md)

    def test_ac18_existing_cli_options(self):
        for verb in ("ask", "reproduce", "evaluate"):
            p = subprocess.run([sys.executable,str(ROOT/"start.py"),verb,"--help"], capture_output=True,
                               text=True, encoding="utf-8", timeout=15)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("--provider", p.stdout)
