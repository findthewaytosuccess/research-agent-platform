"""Validate the entire executable binding before creating any ledger entry."""

import csv
import io
import math
from pathlib import Path
import platform
from importlib import metadata
import subprocess

from .contracts import Fault, MIB, POLICY, canonical, fields, integer, parse, require, sha
from .evidence import locate
from .store import validate_plan

ROOT = Path(__file__).resolve().parents[2]
# Input values name an external file (None) or a strictly typed upstream port.
HANDLERS = {
    "python.ols.v1": ("experiment_execution", {"code": None, "data": None, "labels": None, "methods": None}, "", ("predictions", "metrics")),
    "numerical_project.v1": ("experiment_execution", {"code": None,"data": None,"labels": None,"methods": None}, "", ("predictions","metrics")),
    "forecast_score.v1": ("experiment_execution", {"table": None, "protocol": None, "forecasts": None}, "", ("metrics",)),
    "retrieval_ablation.v1": ("experiment_execution", {"rankings": None, "labels": None, "protocol": None, "corpus": None, "queries": None}, "", ("metrics",)),
    "text_excerpt.v1": ("evidence_review", {"text": None}, "spans", ("excerpts",)),
    "table_mean.v1": (
        "experiment_execution",
        {"table": None},
        "column expected absolute_tolerance unit data_kind",
        ("bundle", "observation", "native_verification", "receipt"),
    ),
    "replay_table.v1": (
        "independent_verification",
        {"bundle": ("table_mean.v1", "bundle")},
        "",
        ("verification",),
    ),
    "plot_table.v1": (
        "scientific_plotting",
        {"table": None, "verification": ("replay_table.v1", "verification")},
        "x_column y_column x_unit y_unit title data_kind",
        ("figure",),
    ),
    "render_report.v1": (
        "report_writing",
        {
            "excerpts": ("text_excerpt.v1", "excerpts"),
            "observation": ("table_mean.v1", "observation"),
            "verification": ("replay_table.v1", "verification"),
            "figure": ("plot_table.v1", "figure"),
        },
        "title",
        ("report", "claims", "evidence_index", "summary"),
    ),
}


def fingerprint():
    paths = sorted(
        [
            *(ROOT / "reproproof").rglob("*.py"),
            ROOT / "start.py",
            *ROOT.glob("requirements*.txt"),
            *ROOT.glob("requirements*.in"),
        ]
    )
    packages = {}
    for name in ("matplotlib", "numpy", "pypdf", "Pillow", "pywin32"):
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    manifest = dict(
        policy_version=POLICY,
        python=platform.python_version(),
        packages=packages,
        files={p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in paths},
    )
    return manifest, sha(canonical(manifest))


def git_head():
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL, timeout=4, text=True
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def csv_values(raw, columns, unique_x=False):
    code = "INVALID_BINDING"
    require(len(raw) <= 8 * MIB, "SOURCE_TOO_LARGE")
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = next(rows, [])
        require(
            1 <= len(header) <= 64 and len(set(header)) == len(header) and all(k.strip() for k in header),
            code,
        )
        require(all(c in header for c in columns), code)
        indices = [header.index(c) for c in columns]
        values = []
        seen = set()
        for row in rows:
            require(len(row) == len(header) and len(values) < 100000, code)
            nums = tuple(float(row[i]) for i in indices)
            require(all(math.isfinite(n) for n in nums), code)
            if unique_x:
                require(nums[0] not in seen, code)
                seen.add(nums[0])
            values.append(nums)
        require(values, code)
        return values
    except (UnicodeError, csv.Error, OverflowError, ValueError) as exc:
        if isinstance(exc, Fault):
            raise
        raise Fault(code) from None


def validate(reg, db, b):
    code = "INVALID_BINDING"
    fields(b, "binding_schema_version project_id plan_ref bindings question_resolutions limits", code)
    require(integer(b["binding_schema_version"], 1, 1), code)
    require(b["project_id"] == reg.project, "PROJECT_MISMATCH")
    require(reg.record(db, b["plan_ref"])["kind"] == "plan", code)
    plan = validate_plan(reg.read(db, b["plan_ref"]))
    require(plan["status"] == "proposed", "UNRESOLVED_QUESTION")
    qs = b["question_resolutions"]
    require(type(qs) is list and len(qs) == len(plan["open_questions"]), "UNRESOLVED_QUESTION")
    for q in qs:
        fields(q, "question_index answer", "UNRESOLVED_QUESTION")
        require(
            integer(q["question_index"], 0, len(qs) - 1)
            and isinstance(q["answer"], str)
            and 1 <= len(q["answer"].strip()) <= 1000,
            "UNRESOLVED_QUESTION",
        )
    require(len({q["question_index"] for q in qs}) == len(qs), "UNRESOLVED_QUESTION")
    limits = b["limits"]
    fields(limits, "max_concurrency timeout_seconds max_attempts", code)
    for field, low, high in (("max_concurrency", 1, 2), ("timeout_seconds", 5, 300), ("max_attempts", 1, 3)):
        require(integer(limits[field], low, high), code)
    spec = b["bindings"]
    tasks = {t["id"]: t for t in plan["tasks"]}
    require(type(spec) is list and len(spec) == len(tasks), code)
    by_id = {}
    shape_errors = []
    for index, row in enumerate(spec):
        try:
            fields(row, "task_id handler inputs parameters", code)
            tid = row["task_id"]
            h = row["handler"]
            require(type(tid) is str and tid in tasks and tid not in by_id, code)
            require(
                isinstance(h, str) and h in HANDLERS and tasks[tid]["kind"] == HANDLERS[h][0],
                "UNSUPPORTED_HANDLER",
            )
            by_id[tid] = row
        except Fault as exc:
            shape_errors.append(f"bindings[{index}]/{exc.code}")
    if shape_errors:
        raise Fault(
            "UNSUPPORTED_HANDLER" if all(v.endswith("/UNSUPPORTED_HANDLER") for v in shape_errors) else code,
            ", ".join(shape_errors),
        )
    refs = set()
    errors = []
    for tid in plan["topological_order"]:
        row = by_id[tid]
        h = row["handler"]
        ins = row["inputs"]
        p = row["parameters"]
        _, ports, params, _ = HANDLERS[h]
        try:
            fields(ins, " ".join(ports), code)
            fields(p, params, code)
            files = {}
            for port, expected in ports.items():
                source = ins[port]
                if expected is None:
                    fields(source, "artifact_ref", code)
                    r = source["artifact_ref"]
                    require(reg.record(db, r)["kind"] == "file", code)
                    files[port] = reg.read(db, r)
                    refs.add(r)
                else:
                    fields(source, "task_id slot", code)
                    parent = source["task_id"]
                    require(
                        type(parent) is str
                        and parent in tasks[tid]["depends_on"]
                        and (by_id[parent]["handler"], source["slot"]) == expected,
                        code,
                    )
            for k, n in (
                ("column", 120),
                ("x_column", 120),
                ("y_column", 120),
                ("unit", 80),
                ("x_unit", 80),
                ("y_unit", 80),
                ("title", 160),
            ):
                if k in p:
                    require(isinstance(p[k], str) and p[k].strip() and len(p[k]) <= n, code)
            if "data_kind" in p:
                require(p["data_kind"] in ("test_fixture", "user_provided"), code)
            if h == "forecast_score.v1":
                from ..harness.runtime import replay
                replay(files["table"],parse(files["protocol"]),parse(files["forecasts"]))
            if h == "retrieval_ablation.v1":
                from ..analyst.retrieval import evaluate_frozen
                evaluate_frozen(*(parse(files[k]) for k in ("rankings","labels","protocol","corpus","queries")))
            elif h == "text_excerpt.v1":
                require(type(p["spans"]) is list and 1 <= len(p["spans"]) <= 8, code)
                for span in p["spans"]:
                    fields(span, "char_start char_end", code)
                    locate(files["text"], dict(type="text_span", **span))
            elif h == "table_mean.v1":
                require(
                    all(
                        type(p[k]) in (int, float) and math.isfinite(p[k])
                        for k in ("expected", "absolute_tolerance")
                    )
                    and p["absolute_tolerance"] >= 0,
                    code,
                )
                csv_values(files["table"], [p["column"]])
            elif h == "plot_table.v1":
                require(p["x_column"] != p["y_column"] or p["x_unit"] == p["y_unit"], code)
                replay = by_id[ins["verification"]["task_id"]]
                table = by_id[replay["inputs"]["bundle"]["task_id"]]
                source = table["parameters"]
                require(
                    ins["table"] == table["inputs"]["table"]
                    and p["y_column"] == source["column"]
                    and p["y_unit"] == source["unit"]
                    and p["data_kind"] == source["data_kind"],
                    code,
                )
                csv_values(files["table"], [p["x_column"], p["y_column"]], True)
            elif h == "render_report.v1":
                replay = by_id[ins["verification"]["task_id"]]
                figure = by_id[ins["figure"]["task_id"]]
                require(
                    replay["inputs"]["bundle"]["task_id"] == ins["observation"]["task_id"]
                    and figure["inputs"]["verification"] == ins["verification"],
                    code,
                )
        except (TypeError, KeyError, OverflowError, ValueError) as exc:
            errors.append(tid + "/" + (exc.code if isinstance(exc, Fault) else code))
    require(not errors, code, ", ".join(errors))
    return plan, by_id, sorted(refs)
