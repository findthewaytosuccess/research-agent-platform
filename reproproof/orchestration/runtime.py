"""Immutable numerical project bindings, offline score, and reproducible source delivery."""

import hashlib
import json
import math
from decimal import Decimal, localcontext
from pathlib import Path

from ..analyst.model import save
from ..research_runtime import ledger, scheduler
from ..research_runtime.contracts import canonical
from ..task_dag import finalize
from .pi_rpc import compute


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def score(predictions, labels, methods):
    if (
        not isinstance(predictions, dict)
        or set(predictions) != set(methods)
        or not labels
    ):
        raise ValueError("Missing method or test cases")
    result = {}
    with localcontext() as ctx:
        ctx.prec = 50
        for k in methods:
            xs = predictions[k]
            if (
                not isinstance(xs, list)
                or len(xs) != len(labels)
                or not all(
                    type(v) in (int, float) and math.isfinite(v) for v in xs + labels
                )
            ):
                raise ValueError("Invalid test predictions")
            ds = [Decimal(str(a)) - Decimal(str(b)) for a, b in zip(xs, labels)]
            result[k] = {
                "n": len(ds),
                "MAE": float(sum(map(abs, ds)) / len(ds)),
                "RMSE": float((sum(d * d for d in ds) / len(ds)).sqrt()),
            }
    return result


def submit(reg, dest, code, data, labels, methods, remaining, *, handler="numerical_project.v1"):
    dest.mkdir(exist_ok=True)
    payload = dict(code=code, data=data, labels=labels, methods=list(methods))
    refs = {}
    for k, v in payload.items():
        p = dest / (k + ".json")
        save(p, v)
        refs[k] = reg.register(p, "project-" + k)["record"]["ref"]
    title = (
        "Execute frozen scientific modules and independently score held-out predictions"
    )
    plan_path = dest / "plan.json"
    if not plan_path.exists():
        save(
            plan_path,
            finalize(
                dict(
                    tasks=[
                        dict(
                            id="T1",
                            kind="experiment_execution",
                            title=title,
                            description=title,
                            depends_on=[],
                            expected_outputs=["predictions", "metrics"],
                        )
                    ],
                    open_questions=[],
                ),
                title,
                "offline",
                None,
            ),
        )
    pref = reg.register(plan_path)["record"]["ref"]
    path = dest / "binding.json"
    if not path.exists():
        if remaining < 5:
            raise ValueError("Insufficient time for formal execution")
        save(
            path,
            dict(
                binding_schema_version=1,
                project_id=reg.project,
                plan_ref=pref,
                question_resolutions=[],
                limits=dict(
                    max_concurrency=1,
                    max_attempts=2,
                    timeout_seconds=min(45, int(remaining)),
                ),
                bindings=[
                    dict(
                        task_id="T1",
                        handler=handler,
                        inputs={k: {"artifact_ref": v} for k, v in refs.items()},
                        parameters={},
                    )
                ],
            ),
        )
    rid = ledger.create(reg, path, "project-" + digest([payload, pref])[:36])["run_id"]
    st = ledger.status(reg, rid)
    if st["status"] not in {"succeeded", "failed", "cancelled"}:
        st = scheduler.schedule(
            reg, rid, resume=st["status"] in {"running", "interrupted"}
        )
    if st["status"] != "succeeded":
        raise ValueError("Formal Runtime status: " + st["status"])
    with reg.db() as db:
        vals = {k: json.loads(reg.read(db, r)) for k, r in st["outputs"]["T1"].items()}
        row = db.execute(
            "SELECT data FROM attempts WHERE run=? AND task='T1' ORDER BY no DESC LIMIT 1",
            (rid,),
        ).fetchone()
    usage_path = reg.local(json.loads(row[0])["workdir"]) / "compute-usage.json"
    timing = json.loads(usage_path.read_bytes()) if usage_path.is_file() else None
    return dict(run_id=rid, refs=st["outputs"]["T1"], compute_usage=timing, **vals)


def replay(directory, rerun=True):
    d = Path(directory)
    spec = json.loads((d / "run-spec.json").read_bytes())
    load = lambda name: json.loads((d / name).read_bytes())
    code = {
        k: (d / "source" / k).read_text(encoding="utf8") for k in spec["module_hashes"]
    }
    if digest(code) != spec["code_sha256"]:
        raise ValueError("Frozen code digest differs")
    data, labels, pred = (
        load("data.json"),
        load("labels.json"),
        load("predictions.json"),
    )
    if (
        digest([data, labels]) != spec["data_sha256"]
        or digest(pred) != spec["predictions_sha256"]
    ):
        raise ValueError("Input or predictions changed")
    if rerun and compute(code, data) != pred:
        raise ValueError("Independent project rerun differs")
    expected = score(pred, labels, spec["methods"])
    if expected != load("metrics.json"):
        raise ValueError("Independent metric differs")
    return dict(
        recomputed=True, code_rerun=rerun, metrics=expected, code_sha256=digest(code)
    )
