"""Submit a frozen table and predictions for an independent Runtime replay."""

import csv
import hashlib
import io
import json
import math
import re
from pathlib import Path
from collections import defaultdict
from decimal import Decimal, localcontext
from uuid import uuid4

from ..analyst.model import save
from ..research_runtime import ledger, scheduler
from ..task_dag import finalize


def replay(raw, protocol, forecasts):
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    cut = int(len(rows) * Decimal(str(protocol.get("train_fraction", 0.8))))
    if (
        cut < 3
        or cut >= len(rows)
        or [p["index"] for p in forecasts] != list(range(cut, len(rows)))
    ):
        raise ValueError("Frozen chronological split differs")
    time = [Decimal(r[protocol["time_column"]]) for r in rows]
    if any(not t.is_finite() for t in time) or any(
        a >= b for a, b in zip(time, time[1:])
    ):
        raise ValueError("Source time is not strictly ordered")
    methods = set(forecasts[0]["prediction"])
    errors = defaultdict(list)
    if not methods or len(methods) > 12:
        raise ValueError("Missing forecast methods")
    with localcontext() as ctx:
        ctx.prec = 50
        for r in forecasts:
            if set(r["prediction"]) != methods:
                raise ValueError("Missing paired prediction")
            actual = Decimal(rows[r["index"]][protocol["value_column"]])
            for method, value in r["prediction"].items():
                diff = abs(actual - Decimal(str(value)))
                if not diff.is_finite():
                    raise ValueError("Nonfinite forecast")
                errors[method].append(diff)
        return {
            k: dict(
                n=len(v),
                MAE=float(sum(v) / len(v)),
                RMSE=float((sum(x * x for x in v) / len(v)).sqrt()),
            )
            for k, v in sorted(errors.items())
        }


def reusable_forecasts(reg, previous, args, raw, instruction, tool="numeric.forecast", digest=None):
    """Reuse only accepted numeric.forecast outputs for an explicit reporting-only change."""
    from . import experiment
    if not previous or not re.search(r"(?:只|仅).{0,6}(?:主指标|报告指标|评分指标)|reporting metric only", instruction, re.I):
        return None
    for rec in reversed(previous.get("harness", {}).get("actions", [])):
        if rec.get("tool") != tool or rec.get("status") != "observed" or rec.get("capability_digest") != digest:
            continue
        with reg.db() as db:
            obs = json.loads(reg.read(db, rec["ref"]))
            if not obs.get("verification"):
                continue
            run = ledger.run(db, obs["verification"]["run_id"])
            code_hash = hashlib.sha256(Path(experiment.__file__).read_bytes()).hexdigest()
            if (run["status"] != "succeeded" or run["toolchain_manifest"]["files"].get("reproproof/harness/experiment.py") != code_hash):
                continue
            ports = run["bindings"]["T1"]["inputs"]
            refs = {k: v["artifact_ref"] for k, v in ports.items()}
            if json.loads(reg.read(db, refs["protocol"])) != args or reg.read(db, refs["table"]) != raw:
                continue
            return json.loads(reg.read(db, refs["forecasts"])), dict(
                action="rescore", source_revision=previous["revision"], forecasts_ref=refs["forecasts"],
                previous_metrics_ref=obs["verification"]["metrics_ref"], evaluation_scope="descriptive_rescore")
    return None


def verify(reg, work, raw, params, predictions, observed, remaining):
    work = work / "runtime"
    work.mkdir()
    for name, data in (("protocol", params), ("forecasts", predictions)):
        save(work / (name + ".json"), data)
    (work / "input.csv").write_bytes(raw)
    files = {
        "table": "input.csv",
        "protocol": "protocol.json",
        "forecasts": "forecasts.json",
    }
    refs = {
        name: reg.register(work / fn, "forecast-" + name)["record"]["ref"]
        for name, fn in files.items()
    }
    title = "Replay chronological predictions against frozen measurements"
    draft = {
        "tasks": [
            dict(
                id="T1",
                kind="experiment_execution",
                title=title,
                description=title,
                depends_on=[],
                expected_outputs=["metrics"],
            )
        ],
        "open_questions": [],
    }
    save(work / "plan.json", finalize(draft, title, "offline", None))
    ref = reg.register(work / "plan.json")["record"]["ref"]
    if remaining < 5:
        raise ValueError("Insufficient time for independent verification")
    binding = dict(
        binding_schema_version=1,
        project_id=reg.project,
        plan_ref=ref,
        question_resolutions=[],
        limits=dict(
            max_concurrency=1, max_attempts=1, timeout_seconds=min(90, int(remaining))
        ),
        bindings=[
            dict(
                task_id="T1",
                handler="forecast_score.v1",
                parameters={},
                inputs={k: {"artifact_ref": v} for k, v in refs.items()},
            )
        ],
    )
    save(work / "binding.json", binding)
    rid = ledger.create(reg, work / "binding.json", "forecast-" + uuid4().hex)["run_id"]
    state = scheduler.schedule(reg, rid)
    if state["status"] != "succeeded":
        raise ValueError("Runtime verification " + state["status"])
    output = state["outputs"]["T1"]["metrics"]
    with reg.db() as db:
        checked = json.loads(reg.read(db, output))
    for row in observed["metrics"]:
        other = checked[row["method"]]
        if row["n"] != other["n"] or any(
            not math.isclose(row[k], other[k], rel_tol=1e-12, abs_tol=1e-12)
            for k in ("MAE", "RMSE")
        ):
            raise ValueError("Independent score disagrees")
    receipt = dict(run_id=rid, metrics_ref=output, metrics=checked, inputs=refs)
    save(work / "verification.json", receipt)
    return {"run_id": rid, "metrics_ref": output}
