"""Evaluate chronological predictions outside the prediction handler."""

import ast
import csv
import json
import math
import os
import statistics
import subprocess
import sys

from ..analyst.model import save


def numeric(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("Nonfinite measurement")
    return value


def validate_expression(source):
    if not isinstance(source, str) or len(source) > 240:
        raise ValueError("Expected a bounded numeric expression")
    tree = ast.parse(source, mode="eval")
    allowed = (
        ast.Expression,
        ast.Name,
        ast.Load,
        ast.Call,
        ast.Subscript,
        ast.Slice,
        ast.Constant,
        ast.UnaryOp,
        ast.USub,
        ast.BinOp,
        ast.Add,
        ast.Sub,
        ast.Mult,
        ast.Div,
    )
    funcs = {"median", "mean", "min", "max", "abs"}
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise ValueError("Unsupported numeric expression")
        if isinstance(node, ast.Name) and node.id not in funcs | {"history"}:
            raise ValueError("Unknown numeric name")
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name)
            or node.func.id not in funcs
            or node.keywords
        ):
            raise ValueError("Unsupported numeric function")
        if isinstance(node, ast.Constant) and (
            type(node.value) not in (int, float) or abs(node.value) > 1e7
        ):
            raise ValueError("Unsupported constant")
        if isinstance(node, ast.Subscript) and not (
            isinstance(node.value, ast.Name) and node.value.id == "history"
        ):
            raise ValueError(
                "Use the literal variable history for past values, e.g. history[-1]. Supply prediction methods only; the host computes the errors."
            )
    return ast.unparse(tree)


def generated(expressions, values, start, work, timeout):
    if not isinstance(expressions, dict) or not 1 <= len(expressions) <= 6:
        raise ValueError("Provide 1–6 prediction methods")
    functions = {
        key: validate_expression(val)
        for key, val in expressions.items()
        if isinstance(key, str) and 0 < len(key) <= 64
    }
    if len(functions) != len(expressions):
        raise ValueError("Invalid method name")
    # Only validated expressions enter this numeric function; generated code receives past observations.
    fields = ", ".join(repr(k) + ": float(" + v + ")" for k, v in functions.items())
    code = (
        "import json, sys\nfrom statistics import mean, median\n"
        "def predict(history):\n    return {" + fields + "}\n"
        'data=json.load(sys.stdin)\nrows=data["values"]\n'
        'json.dump([{"index": i, "prediction": predict(rows[:i])} for i in range(data["start"],len(rows))],sys.stdout,allow_nan=False)\n'
    )
    script = work / "predict.py"
    script.write_text(code, encoding="utf8")
    save(work / "call.json", dict(values=values, start=start))
    cmd = [sys.executable, "-I", str(script.resolve())]
    save(work / "command.json", cmd)
    with (
        (work / "call.json").open("rb") as inp,
        (work / "stdout.log").open("wb") as stdout,
        (work / "stderr.log").open("wb") as stderr,
    ):
        proc = subprocess.run(
            cmd,
            stdin=inp,
            stdout=stdout,
            stderr=stderr,
            cwd=work,
            timeout=timeout,
            env={
                k: v
                for k, v in os.environ.items()
                if k.upper() in {"SYSTEMROOT", "TEMP", "TMP", "WINDIR"}
            },
        )
    if proc.returncode:
        raise ValueError(
            "Numeric script failed: "
            + (work / "stderr.log").read_text(errors="replace").splitlines()[-1][:240]
        )
    return json.loads((work / "stdout.log").read_bytes())


def split(rows, params):
    index = params["time_column"]
    target = params["value_column"]
    times = [numeric(r[index]) for r in rows]
    values = [numeric(r[target]) for r in rows]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("Time column must be strictly increasing")
    fraction = numeric(params.get("train_fraction", 0.8))
    if not 0.1 <= fraction <= 0.95 or len(rows) > 5000:
        raise ValueError("Invalid split or series size")
    from decimal import Decimal
    start = int(len(values) * Decimal(str(fraction)))
    if start < 3 or start >= len(rows):
        raise ValueError("Insufficient chronological observations")
    return values, start


def table(work, name, rows):
    if not rows or not isinstance(rows[0], dict):
        raise ValueError("Empty or invalid observation table")
    with (work / name).open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def chart(work, metrics, x, y):
    from matplotlib.figure import Figure

    fig = Figure(figsize=(5, 3), layout="constrained")
    ax = fig.subplots()
    ax.bar(
        [str(r[x]) for r in metrics], [numeric(r[y]) for r in metrics], color="#247467"
    )
    ax.set_ylabel(y)
    for suffix in ("svg", "pdf", "png"):
        fig.savefig(work / ("comparison." + suffix), dpi=130)


def assess(predictions, rows, params, work, primary='MAE'):
    if primary not in ('RMSE','MAE'):raise ValueError('Unknown primary metric')
    values, start = split(rows, params)
    if not isinstance(predictions, list) or [
        p.get("index") for p in predictions
    ] != list(range(start, len(values))):
        raise ValueError("Prediction coverage or ordering differs from the protocol")
    methods = sorted(predictions[0]["prediction"])
    if not methods or len(methods) > 12:
        raise ValueError("Require named prediction methods")
    observed = []
    for item in predictions:
        i = item["index"]
        pred = item["prediction"]
        if sorted(pred) != methods:
            raise ValueError("Incomplete method coverage")
        for name in methods:
            predicted = numeric(pred[name])
            observed.append(
                dict(
                    time=rows[i][params["time_column"]],
                    method=name,
                    actual=values[i],
                    prediction=predicted,
                    absolute_error=abs(predicted - values[i]),
                )
            )
    metrics = []
    for name in methods:
        errors = [r["absolute_error"] for r in observed if r["method"] == name]
        metrics.append(
            dict(
                method=name,
                n=len(errors),
                MAE=statistics.mean(errors),
                RMSE=math.sqrt(statistics.mean(x * x for x in errors)),
            )
        )
    table(work, "predictions.csv", observed)
    table(work, "metrics.csv", metrics)
    chart(work, metrics, "method", primary)
    return {
        "metrics": metrics,
        "test_rows": len(predictions),
        "history_rows": start,
        "metric": primary,
        "direction": "lower",
        "first_test_time": observed[0]["time"],
        "verified": "independently scored every chronological forecast",
    }
