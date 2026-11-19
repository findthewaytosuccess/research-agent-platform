"""Execute three offline fixture workflows and export the accepted evidence."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.task_dag import finalize
from reproproof.research_runtime.bindings import HANDLERS
DEMO_HANDLERS = ("text_excerpt.v1","table_mean.v1","replay_table.v1","plot_table.v1","render_report.v1")
from reproproof.research_runtime.contracts import unprotected

FIXTURE_TEXT = "TEST FIXTURE — three synthetic measurements."


def fixture_plan():
    dependencies = [[], [], ["T2"], ["T3"], ["T1", "T2", "T3", "T4"]]
    tasks = []
    for i, name in enumerate(DEMO_HANDLERS, 1):
        kind, _, __, slots = HANDLERS[name]
        tasks.append(
            dict(
                id=f"T{i}",
                kind=kind,
                title=name,
                description="计划执行受限的合成测量示例。",
                depends_on=dependencies[i - 1],
                expected_outputs=list(slots),
            )
        )
    return finalize(
        dict(tasks=tasks, open_questions=[]),
        "TEST FIXTURE：摘录测量说明，独立核验全表均值并绘图。",
        "offline",
        None,
    )


def fixture_binding(project, plan, text, csv, expected=4):
    def art(r):
        return dict(artifact_ref=r)

    def port(i, s):
        return dict(task_id=f"T{i}", slot=s)

    ins = [
        dict(text=art(text)),
        dict(table=art(csv)),
        dict(bundle=port(2, "bundle")),
        dict(table=art(csv), verification=port(3, "verification")),
        dict(
            excerpts=port(1, "excerpts"),
            observation=port(2, "observation"),
            verification=port(3, "verification"),
            figure=port(4, "figure"),
        ),
    ]
    params = [
        dict(spans=[dict(char_start=0, char_end=len(FIXTURE_TEXT))]),
        dict(
            column="value",
            expected=expected,
            absolute_tolerance=0,
            unit="dimensionless",
            data_kind="test_fixture",
        ),
        {},
        dict(
            x_column="sample",
            y_column="value",
            x_unit="index",
            y_unit="dimensionless",
            title="TEST FIXTURE measurements",
            data_kind="test_fixture",
        ),
        dict(title="TEST FIXTURE measurement report"),
    ]
    return dict(
        binding_schema_version=1,
        project_id=project,
        plan_ref=plan,
        question_resolutions=[],
        limits=dict(max_concurrency=2, timeout_seconds=120, max_attempts=2),
        bindings=[
            dict(task_id=f"T{i+1}", handler=h, inputs=ins[i], parameters=params[i])
            for i, h in enumerate(DEMO_HANDLERS)
        ],
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    out = unprotected(args.out)
    out.mkdir(parents=True, exist_ok=False)
    src = out / "inputs"
    src.mkdir()
    reg = out / "registry"
    project = "runtime-demo"

    def call(op, *args):
        command = [
            sys.executable,
            str(ROOT / "start.py"),
            op,
            "--registry",
            str(reg),
            "--project-id",
            project,
            *map(str, args),
        ]
        proc = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=420)
        if proc.returncode:
            raise RuntimeError(f"{op} exited {proc.returncode}: " + (proc.stderr or proc.stdout)[-1600:])
        return json.loads(proc.stdout)

    def store(name, value):
        path = src / name
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    call("artifact-init")
    plan = call("artifact-register-plan", "--plan", store("plan.json", fixture_plan()))["record"]["ref"]
    source = src / "source.txt"
    source.write_text(FIXTURE_TEXT + "\n", encoding="utf-8")
    text = call("artifact-register", "--key", "note", "--file", source)["record"]["ref"]
    table = src / "table.csv"
    table.write_bytes(b"sample,value\n1,2\n2,4\n3,6\n")
    csv = call("artifact-register", "--key", "measurements", "--file", table)["record"]["ref"]
    runs = []
    for scenario, expected, answer in [("D1", 4, 4), ("D2", 5, 4), ("D3", 6, 6)]:
        if scenario == "D3":
            table.write_bytes(b"sample,value\n1,2\n2,4\n3,12\n")
            csv = call("artifact-register", "--key", "measurements", "--file", table)["record"]["ref"]
            table.unlink()  # Only this demo's own generated input.
            current = call("workflow-resume", "--run-id", runs[0]["run_id"])
            assert current["outputs"] == runs[0]["outputs"]
        b = fixture_binding(project, plan, text, csv, expected)
        run = call("workflow-create", "--request-key", scenario, "--binding", store(scenario + ".json", b))
        rid = run["run_id"]
        state = call("workflow-start", "--run-id", rid)
        assert state["status"] == "succeeded"
        assert all(t["attempt_count"] == 1 for t in state["tasks"])
        dest = out / scenario
        exported = call("workflow-export", "--run-id", rid, "--out", dest)
        summary = json.loads((dest / "summary.json").read_text(encoding="utf-8"))
        assert (
            summary["value"] == answer
            and summary["checked_value"] == str(answer)
            and summary["row_count"] == 3
        )
        assert summary["native_status"] == ("mismatch" if scenario == "D2" else "supported")
        assert summary["verification_recomputed"] and summary["figure_status"] == "completed"
        assert "TEST FIXTURE" in (dest / "report.md").read_text(encoding="utf-8")
        evidence = json.loads((dest / "evidence_index.json").read_text(encoding="utf-8"))
        assert call("evidence-check", "--evidence-id", evidence[0]["evidence_id"])["locator_ok"]
        graph = call("artifact-lineage", "--ref", state["outputs"]["T5"]["report"])
        (dest.parent / (scenario + "-lineage.json")).write_text(json.dumps(graph, indent=2), encoding="utf-8")
        runs.append(
            dict(
                scenario=scenario,
                **state,
                summary=summary,
                report=str(dest / "report-view.md"),
                export=exported,
            )
        )
    (out / "demo.json").write_text(json.dumps(runs, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        json.dumps(
            dict(passed=True, result=str(out / "demo.json"), runs=[r["run_id"] for r in runs]), indent=2
        )
    )


if __name__ == "__main__":
    main()
