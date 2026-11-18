"""Reviewed, deterministic CPU worker for one registered paper experiment.

Only standard-library arithmetic and local protocol/output files are used.
This process is NOT an OS security sandbox and does not execute external code.
"""
import argparse
import csv
import json
import math
from pathlib import Path


METHODS = ("sgd", "adam", "amsgrad", "amsgrad_without_max")
FIELDS = ("method", "t", "gradient", "x_before", "x_after", "v", "normalizer", "step_size", "loss", "cumulative_regret")


def produce(protocol, output):
    p = protocol["parameters"]
    c, alpha, steps = p["C"], p["alpha"], p["steps"]
    if not (2 < c <= 10 and 0 < alpha < math.sqrt(1 - 1 / (1 + c * c))
            and type(steps) is int and 30 <= steps <= 12000 and steps % 3 == 0):
        raise ValueError("protocol outside reviewed arithmetic budget")
    b = 1 / (1 + c * c)
    output.mkdir(parents=True, exist_ok=True)
    metrics = {}
    with (output / "trajectories.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        for method in METHODS:
            phase = "baseline" if method == "sgd" else "ablation" if method == "amsgrad_without_max" else "method"
            print(json.dumps({"phase": phase, "method": method}, ensure_ascii=False), flush=True)
            x, v, maximum, incurred, gradients = 1.0, 0.0, 0.0, 0.0, 0.0
            minimum_x, cycles = 1.0, []
            for t in range(1, steps + 1):
                g = c if t % 3 == 1 else -1.0
                before = x
                loss = g * before
                incurred += loss
                gradients += g
                v = b * v + (1 - b) * g * g
                maximum = max(maximum, v)
                denominator = 1.0 if method == "sgd" else math.sqrt(maximum if method == "amsgrad" else v)
                step_size = alpha / math.sqrt(t)
                x = max(-1.0, min(1.0, before - step_size * g / denominator))
                regret = incurred + abs(gradients)
                minimum_x = min(minimum_x, before, x)
                if t % 3 == 0:
                    cycles.append(x)
                writer.writerow(dict(zip(FIELDS, (method, t, g, before, x, v, denominator,
                                                   step_size, loss, regret))))
            metrics[method] = {"endpoint": x, "average_regret": regret / steps,
                               "cumulative_regret": regret, "min_iterate": minimum_x,
                               "cycle_endpoint_min": min(cycles), "cycle_endpoint_max": max(cycles)}
    (output / "worker-metrics.json").write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({"phase": "evaluate", "rows_written": steps * len(METHODS)}), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    protocol = json.loads(args.protocol.read_text(encoding="utf-8"))
    if protocol.get("recipe_id") != "adam_counterexample":
        raise ValueError("unregistered recipe")
    produce(protocol, args.out)


if __name__ == "__main__":
    main()
