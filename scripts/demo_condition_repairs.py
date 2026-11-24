"""Replay a public synthetic chronological OLS experiment through the research service."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reproproof.analyst.model import Meter, save
from reproproof.analyst.service import start_research
from reproproof.harness.catalog import Catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--provider", choices=["scripted", "deepseek", "local"], default="scripted"
    )
    opts = parser.parse_args()
    work = opts.out.resolve()
    work.mkdir(parents=True, exist_ok=False)
    source = work / "synthetic-calibration.csv"
    with source.open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["time", "reading"])
        for i in range(20):
            writer.writerow([i, 3 * i + 7 + (2 if i >= 14 and i % 2 else 0)])
    dataset = Catalog(work).dataset(source, public=True)
    profile = "local" if opts.provider == "scripted" else opts.provider
    verdicts = []
    for metric in ("均方根误差", "平均绝对百分比误差"):
        q = f"请在 CPU 实际做一元线性回归，以 time 预测 reading。前七成数据用于训练，主指标改为{metric}。若不支持该指标，说明缺口。"
        meter = Meter(
            profile, dict(model_calls=12, total_tokens=48000, wall_time_seconds=150)
        )
        if opts.provider == "scripted":

            def plan(role, *args):
                if role == "next_action":
                    return (
                        {"action": "use", "id": "python.ols"}
                        if not decisions.pop()
                        else {"action": "finish"}
                    )
                if role == "bind_arguments":
                    return {
                        "arguments": {"time_column": "time", "value_column": "reading"}
                    }
                if role == "verify_conclusion":
                    return {"complete": True, "answer": "已记录 CPU 实验结果。"}
                raise ValueError(role)

            decisions = [True] * 12 + [False]
            meter.call = plan
        start = time.monotonic()
        state = start_research(
            dict(
                question=q,
                mode="harness",
                corpus_mode="provided",
                model_profile=profile,
                harness={"dataset": dataset, "tools": ["python.ols"]},
            ),
            work,
            meter=meter,
        )
        folder = Path(state["report"]).parent / "experiment"
        steps = sorted(folder.glob("step-*/protocol.json"))
        receipts = [
            p.parent / "observation.json"
            for p in steps
            if json.loads(p.read_bytes()).get("capability") == "python.ols"
            and (p.parent / "observation.json").exists()
        ]
        result = json.loads(receipts[0].read_bytes()) if receipts else {}
        if metric == "均方根误差":
            ok = (
                result.get("row_ids") == list(range(14, 20))
                and result.get("metric") == "RMSE"
                and math.isclose(
                    result["metrics"]["OLS"]["RMSE"], math.sqrt(2), rel_tol=1e-12
                )
                and state["status"] == "completed"
            )
        else:
            ok = (
                not receipts
                and state["status"] != "completed"
                and any(
                    json.loads(p.read_bytes())
                    .get("conditions", {})
                    .get("fields", {})
                    .get("primary_metric", {})
                    .get("parse_status")
                    == "unsupported"
                    for p in steps
                )
            )
        verdicts.append(
            dict(
                question=q,
                matched=ok,
                research_status=state["status"],
                report=state["report"],
                tool_observation=result,
                model_calls=len(meter.calls),
                tokens=meter.tokens,
                seconds=round(time.monotonic() - start, 2),
            )
        )
        save(
            work / "acceptance.json",
            dict(provider=opts.provider, input_kind="synthetic", cases=verdicts),
        )
        print(metric, state["status"], ok, flush=True)
    return int(not all(c["matched"] for c in verdicts))


if __name__ == "__main__":
    raise SystemExit(main())
