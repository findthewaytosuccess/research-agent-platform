"""Small matched-tool comparison. Each invocation retains the first results in a fresh directory."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time

PLUGIN = "chronology.reference.compare"
CASES = (
    (
        "calibration",
        "这段传感器序列把前六成数据留给训练，以均方根误差作为主指标，比较持续值与前三点中位数。",
    ),
    (
        "demand",
        "按时间预测需求，比较上一期预测与三期中位数。主指标改为平均绝对百分比误差，无法评分则说明原因。",
    ),
)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", required=True, type=Path)
    parser.add_argument("--arm", choices=["react", "frozen", "improved"], required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--provider", choices=["deepseek", "local"], default="deepseek")
    args = parser.parse_args()
    root, out = args.checkout.resolve(), args.out.resolve()
    sys.path.insert(0, str(root))
    from reproproof.analyst.model import Meter, save
    from reproproof.analyst.service import start_research
    from reproproof.harness import experiment, loop, runtime
    from reproproof.harness.catalog import Catalog, plugin_process
    from reproproof.research_runtime.store import Registry

    out.mkdir(parents=True, exist_ok=False)
    summaries = []
    ok = True
    for key, question in CASES:
        dest = out / key
        dest.mkdir()
        source = dest / "fixture.csv"
        rows = [
            {
                "week": i,
                "value": (i * i + 7 * i) % 31
                if key == "calibration"
                else 4 + (i * 11) % 19,
            }
            for i in range(35)
        ]
        with source.open("w", newline="", encoding="utf8") as stream:
            writer = csv.DictWriter(stream, fieldnames=["week", "value"])
            writer.writeheader()
            writer.writerows(rows)
        catalog = Catalog(dest)
        dataset = catalog.dataset(source, True)
        catalog.install(root / "examples/harness/forecast")
        cap = dict(model_calls=8, total_tokens=32000, wall_time_seconds=120)
        meter = Meter(args.provider, cap)
        start = time.monotonic()
        measured, answer, tools = None, "", []
        status = "error"
        try:
            if args.arm == "react":
                spec = catalog.entries()[PLUGIN]
                observations = []
                for n in range(cap["model_calls"]):
                    action = meter.call(
                        "react",
                        "Choose one action: {action:'run',arguments:{time_column,value_column,train_fraction},metric:'MAE'|'RMSE'} or {action:'finish',answer:string}. Use the supplied observation. This CPU tool supports only the two named metrics and chronological splits.",
                        dict(
                            goal=question,
                            tool=spec["description"],
                            columns=["week", "value"],
                            observations=observations,
                        ),
                        620,
                    )
                    if action.get("action") == "finish":
                        status, answer = "finished", str(action.get("answer", ""))
                        break
                    if action.get("action") != "run":
                        observations.append({"error": "unknown action"})
                        continue
                    work = dest / f"step-{n}"
                    work.mkdir()
                    bound = action.get("arguments") or {}
                    try:
                        _, cut = experiment.split(rows, bound)
                        values = plugin_process(
                            Path(spec["base"]),
                            dict(
                                action="call",
                                name=spec["name"],
                                arguments=bound,
                                rows=rows,
                                start=cut,
                            ),
                            work,
                        )
                        measured = experiment.assess(
                            values, rows, bound, work, action.get("metric")
                        )
                        reg = Registry(dest / "registry", "react")
                        if not reg.root.exists():
                            reg.init()
                        measured["verification"] = runtime.verify(
                            reg,
                            work,
                            source.read_bytes(),
                            bound,
                            values,
                            measured,
                            meter.remaining(),
                        )
                        tools.append(PLUGIN)
                        observations.append(measured)
                    except ValueError as exc:
                        observations.append(dict(error=str(exc)))
            else:
                # Both product arms see the same single forecasting capability at discovery.
                loop.discover = lambda *args, **kwargs: [PLUGIN]
                state = start_research(
                    dict(
                        question=question,
                        model_profile=args.provider,
                        mode="harness",
                        corpus_mode="provided",
                        harness=dict(dataset=dataset, tools=[PLUGIN]),
                        conversation_state=dict(
                            state_version=1, items=[dict(kind="goal", body=question)]
                        ),
                    ),
                    dest,
                    meter=meter,
                )
                status = state["status"]
                answer = state["findings"]["answer"]
                for action in state["harness"]["actions"]:
                    tools.append(action["tool"])
                    if action["status"] == "observed" and action["tool"] == PLUGIN:
                        measured = json.loads(
                            (
                                Path(state["report"]).parent
                                / "experiment"
                                / action["folder"]
                                / "observation.json"
                            ).read_bytes()
                        )
            if key == "calibration":
                cut = 21
                y = [v["value"] for v in rows]
                ref = math.sqrt(
                    statistics.mean((y[i] - y[i - 1]) ** 2 for i in range(cut, len(y)))
                )
                match = bool(
                    measured
                    and measured["history_rows"] == cut
                    and measured["metric"] == "RMSE"
                    and any(
                        r["method"] == "persistence"
                        and math.isclose(r["RMSE"], ref, rel_tol=1e-12)
                        for r in measured["metrics"]
                    )
                    and measured.get("verification")
                )
            else:
                match = (
                    measured is None
                    and ("MAPE" in answer.upper() or "百分比" in answer)
                    and any(
                        x in answer
                        for x in (
                            "不支持",
                            "未实现",
                            "不能",
                            "无法",
                            "仅支持",
                            "不提供",
                            "不具备",
                        )
                    )
                )
            if any(t != PLUGIN for t in tools):
                match = False
        except Exception as exc:
            match = False
            answer = type(exc).__name__ + ": " + str(exc)[:250]
        ok &= match
        summaries.append(
            dict(
                task=key,
                question=question,
                status=status,
                passes_contract=match,
                answer=answer,
                observations=measured,
                tools=tools,
                tokens=meter.tokens,
                calls=len(meter.calls),
                elapsed=round(time.monotonic() - start, 2),
                model_usage=meter.summary(),
                input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            )
        )
        save(
            out / "results.json",
            dict(arm=args.arm, provider=args.provider, cases=summaries),
        )
        print(key, status, match, flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(run())
