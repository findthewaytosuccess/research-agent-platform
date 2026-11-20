"""Trusted single-feature OLS adapter. Only the parent scorer receives held-out labels."""

import hashlib

from pathlib import Path
import statistics
import sys

from ..harness.experiment import split
from ..orchestration.runtime import submit


def predict(data):
    train = data["train"]
    fit = statistics.linear_regression([r["x"] for r in train], [r["y"] for r in train])
    return {"OLS": [fit.slope * row["x"] + fit.intercept for row in data["test"]]}


def run(registry, attempt, rows, args, conditions, remaining, revision):
    from ..conversation_protocol import resolved_settings

    fraction, metric = resolved_settings(conditions)
    if args["time_column"] == args["value_column"]:
        raise ValueError("The predictor cannot be its own target")
    values, cut = split(rows, {**args, "train_fraction": fraction})
    xs = [float(row[args["time_column"]]) for row in rows]
    data = dict(
        train=[dict(row_id=i, x=xs[i], y=values[i]) for i in range(cut)],
        test=[dict(row_id=i, x=xs[i]) for i in range(cut, len(rows))],
    )
    code = dict(
        adapter="python.ols.v1",
        sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        python=sys.version.split()[0],
        revision=revision,
        conditions=conditions,
    )
    result = submit(
        registry,
        attempt / "runtime",
        code,
        data,
        values[cut:],
        ["OLS"],
        remaining,
        handler="python.ols.v1",
    )
    return dict(
        metric=metric,
        metrics=result["metrics"],
        row_ids=[r["row_id"] for r in data["test"]],
        environment=code,
        verification=dict(run_id=result["run_id"], **result["refs"]),
    )
