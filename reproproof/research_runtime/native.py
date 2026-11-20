"""The only scientific operations available to the isolated worker."""

from decimal import Decimal, localcontext
import math
from pathlib import Path

from .contracts import Fault, canonical, parse, require
from .evidence import locate

BAD = "NATIVE_VALIDATION_FAILED"


def protocol(params, table_ref):
    return dict(
        id="workflow-table-mean",
        title="Whole-table arithmetic mean",
        adapter="table_summary",
        mode="execute",
        source="source.md",
        inputs={"table": "table.csv"},
        parameters={"operation": "mean", "column": params["column"]},
        claim={"expected": params["expected"], "absolute_tolerance": params["absolute_tolerance"]},
        unit=params["unit"],
        data_kind=params["data_kind"],
        table_ref=table_ref,
    )


def agreement(obs, ver, p):
    metrics = ver["metrics"]
    require(
        obs["operation"] == metrics["operation"] == "mean"
        and type(obs["row_count"]) is int
        and type(metrics["selected_rows"]) is int
        and obs["row_count"] == metrics["selected_rows"] > 0
        and type(obs["value"]) in (float, int)
        and math.isfinite(obs["value"])
        and type(metrics["checked_value"]) is str
        and type(metrics["absolute_tolerance"]) is str,
        BAD,
    )
    with localcontext() as ctx:
        ctx.prec = 60
        value = Decimal(metrics["checked_value"])
        tol = Decimal(str(p["absolute_tolerance"]))
        require(
            Decimal(metrics["absolute_tolerance"]) == tol and abs(Decimal(str(obs["value"])) - value) <= tol,
            BAD,
        )
        agrees = abs(value - Decimal(str(p["expected"]))) <= tol
        require(ver["status"] == ("supported" if agrees else "mismatch"), BAD)
    return agrees


def figure_spec(params, path):
    x, y = params["x_column"], params["y_column"]
    panel = dict(
        id="measurements",
        kind="line",
        title=params["title"],
        x=x,
        y=y,
        x_unit=params["x_unit"],
        unit=params["y_unit"],
        aggregate="none",
        missing="reject",
        number_type="float",
        tolerance={"atol": 0, "rtol": 0},
    )
    return dict(
        kind="statistical",
        provider="offline",
        data_path=str(path),
        data_kind=params["data_kind"],
        panels=[panel],
        units={x: params["x_unit"], y: params["y_unit"]},
        style={"font_family": "DejaVu Sans", "columns": 1, "height_inches": 3.5},
        review={"mode": "geometry", "max_repairs": 1},
    )


class CancelFile:
    def __init__(self, work):
        self.path = work / "cancel"

    def is_set(self):
        return self.path.exists()


def execute(work, request):
    h = request["handler"]
    p = request["parameters"]
    refs = request["refs"]
    if h == "python.ols.v1":
        from . import python_job
        import hashlib, sys
        spec = parse((work / "code.json").read_bytes())
        require(spec["adapter"] == h and spec["python"] == sys.version.split()[0]
                and spec["sha256"] == hashlib.sha256(Path(python_job.__file__).read_bytes()).hexdigest(), BAD)
        return {"predictions": python_job.predict(parse((work / "data.json").read_bytes()))}
    if h == "numerical_project.v1":
        from ..orchestration.pi_rpc import compute
        return {"predictions":compute(parse((work/"code.json").read_bytes()),parse((work/"data.json").read_bytes()),work/"compute-usage.json")}
    if h == "forecast_score.v1":
        from ..harness.runtime import replay
        return {"metrics":replay((work/"table.csv").read_bytes(),parse((work/"protocol.json").read_bytes()),parse((work/"forecasts.json").read_bytes()))}
    if h == "retrieval_ablation.v1":
        from ..analyst.retrieval import evaluate_frozen
        return {"metrics":evaluate_frozen(*(parse((work/(k+".json")).read_bytes()) for k in ("rankings","labels","protocol","corpus","queries")))}
    if h == "text_excerpt.v1":
        raw = (work / "text.txt").read_bytes()
        return {"values": [locate(raw, dict(type="text_span", **s))[0] for s in p["spans"]]}
    if h == "table_mean.v1":
        from ..engine import run_case

        case = protocol(p, refs["table"])
        (work / "case.json").write_bytes(canonical(case))
        (work / "source.md").write_bytes(
            canonical({"scope": "whole CSV, mean", "table_ref": refs["table"], **p})
        )
        native = run_case(work / "case.json", work / "native")
        require(native["status"] in ("supported", "mismatch"), BAD)
        return {"native_id": native["run_id"]}
    if h == "replay_table.v1":
        from ..engine import replay

        case = parse((work / "rebuild/protocol.json").read_bytes())
        require(
            case == request["protocol"]
            and case["adapter"] == "table_summary"
            and case["mode"] == "execute"
            and case["parameters"]["operation"] == "mean",
            BAD,
        )
        replayed = replay(work / "rebuild")
        require(replayed.get("verification_recomputed") is True, BAD)
        return {"replay_result": replayed}
    if h == "plot_table.v1":
        from ..paper_figures.runner import run_figure

        result = run_figure(
            figure_spec(p, work / "table.csv"), work / "native", cancel_event=CancelFile(work)
        )
        require(result["status"] == "completed", BAD)
        return {"task_directory": Path(result["study_dir"]).name}
    if h == "render_report.v1":
        # Worker reads the copies actually delivered. Parent independently derives the
        # same values from evidence selectors before assigning official claim IDs.
        obs = parse((work / "observation.json").read_bytes())
        ver = parse((work / "verification.json").read_bytes())
        return {
            "value": obs["value"],
            "row_count": obs["row_count"],
            "checked_value": ver["replay_result"]["metrics"]["checked_value"],
        }
    raise Fault("UNSUPPORTED_HANDLER")
