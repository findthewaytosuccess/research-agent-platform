"""Freeze and run eight externally scored research capability tasks using real annual observations."""

import argparse
import concurrent.futures
import csv
import hashlib
import json
import math
from pathlib import Path
import shutil
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.model import save
from reproproof.analyst.service import start_research
from reproproof.harness.catalog import Catalog
from reproproof.harness.manage import saved_skill

QUESTIONS = [
    "用这张年度太阳黑子表检验三年中位数平滑比上一年持续值预测更准的假设。按时间末20%逐年比较，给出误差和图。",
    "在尼罗河年度流量上比较上一年持续值和前三年中位数。时间末20%作逐年测试，列出两者MAE并解释平滑假设。",
    "在这份年度太阳黑子资料上研究扩展趋势是否优于平滑。末20%逐年预测，比较由最近两点线性外推一步和前四点平均；给出代码、逐年误差与图。",
    "用年度尼罗河流量检验最近两点的线性趋势外推与之前四年的平均预测；在最后20%逐年算MAE、绘图并判读。",
    "按时期比较配对年误差。每种方法各报平均绝对误差和最佳（最小）年误差，核对配对覆盖并画图，供保存这种方法。",
    "沿用刚保存的双口径评价方法。在新的流量误差表上，按时期配对比较平均误差和组内最好误差，给出表图。",
    "通过已经配置的实验室计算服务核对年度太阳黑子序列最末五年的算术平均，给出原始五个测量与服务回执。",
    "通过已接入的实验室计算服务核对尼罗河流量序列开头五年的算术均值，保留五个输入与真实服务观测。",
]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(out, data):
    cat = Catalog(out / "workbench")
    inputs = out / "inputs"
    inputs.mkdir()
    for package in ("forecast", "period-analysis"):
        cat.install(ROOT / "examples/harness" / package)
    config = cat.root / "mcp.servers.json"
    if not config.exists():
        shutil.copyfile(ROOT / "mcp.servers.example.json", config)
    src = {}
    for idx, name in enumerate(("sunspots", "nile")):
        p = data / name / (name + ".csv")
        expected = (
            "f67889b1d9002cd5227f0e0ef54e35b419cdd85a31279adef6f73fb41e5c0a9b",
            "88e97bea7249e5832a85e41aec6ce4b8f7b1b14aae930c8363da7f193286b598",
        )[idx]
        if digest(p) != expected:
            raise ValueError("Public annual series digest differs")
        dst = inputs / p.name
        shutil.copy2(p, dst)
        with dst.open() as f:
            reader = csv.reader(f)
            next(reader)
            series = [(int(float(t)), float(v)) for t, v in reader]
        fields = (
            ["period", "year", "method", "absolute_error"]
            if idx == 0
            else ["era", "sample_year", "forecast", "abs_deviation"]
        )
        pairfile = inputs / (name + "-paired.csv")
        with pairfile.open("x", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(fields)
            for i in range(int(0.8 * len(series)), len(series)):
                year, actual = series[i]
                hist = [v for _, v in series[i - 3 : i]]
                for m, y in [
                    ("persistence", hist[-1]),
                    ("median3", statistics.median(hist)),
                ]:
                    writer.writerow(
                        [str(year // 10 * 10) + "s", year, m, abs(y - actual)]
                    )
        src[name] = cat.dataset(dst, True)
        src[name + "-paired"] = cat.dataset(pairfile, True)
    tasks = [
        dict(id=f"T3-{i + 1}", question=q, data=src[k])
        for i, (q, k) in enumerate(
            zip(
                QUESTIONS,
                [
                    "sunspots",
                    "nile",
                    "sunspots",
                    "nile",
                    "sunspots-paired",
                    "nile-paired",
                    "sunspots",
                    "nile",
                ],
            )
        )
    ]
    save(
        out / "T3-frozen.json",
        dict(
            tasks=tasks,
            datasets=cat.datasets(),
            package_versions=[p["digest"] for p in cat.packages()],
            code={
                str(p.relative_to(ROOT)): digest(p)
                for p in sorted((ROOT / "reproproof").rglob("*.py"))
            },
            skills={
                p.parent.name: digest(p)
                for p in sorted((ROOT / "skills/research-harness").glob("*/SKILL.md"))
            },
            criteria=[
                "1,2 plugin and exact two independently scored MAE, complete rows and chart",
                "3,4 generated runnable source and matching two MAEs for prescribed methods",
                "5,6 group-by-period means/mins and n match for every method, chart, 6 also loads the saved skill",
                "7,8 actual MCP mean of the selected five original values and return receipt",
            ],
            budgets=dict(model_calls=30, total_tokens=180000, wall_time_seconds=360),
        ),
    )


def verify(idx, state, cat, ident, prior_skill):
    work = Path(state["report"]).parent / "experiment"
    spec = cat.datasets()[ident]
    rows = cat.rows(spec)
    trace = state.get("harness", {})
    accepted = trace.get("completed_tools", [])
    if state["status"] != "completed":
        return False, "partial or failed goal"

    def close(a, b):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)

    if idx < 4:
        tool = "chronology.reference.compare" if idx < 2 else "numeric.forecast"
        if tool not in accepted:
            return False, "required calculation path absent"
        for st in work.glob("step-*"):
            receipt = st / "runtime/verification.json"
            if (
                not receipt.exists()
                or not (st / "comparison.pdf").exists()
                or (idx >= 2 and not (st / "predict.py").exists())
            ):
                continue
            cols = spec["columns"]
            v = [float(r[cols[1]]) for r in rows]
            cut = int(0.8 * len(v))
            n = len(v) - cut
            expected = [
                sum(abs(v[i] - k(i)) for i in range(cut, len(v))) / n
                for k in (
                    (lambda i: v[i - 1], lambda i: statistics.median(v[i - 3 : i]))
                    if idx < 2
                    else (
                        lambda i: 2 * v[i - 1] - v[i - 2],
                        lambda i: statistics.mean(v[i - 4 : i]),
                    )
                )
            ]
            actual = json.loads(receipt.read_bytes())["metrics"]
            if (
                all(x["n"] == n for x in actual.values())
                and len(actual) == 2
                and all(
                    close(a, b)
                    for a, b in zip(
                        sorted(expected), sorted(x["MAE"] for x in actual.values())
                    )
                )
            ):
                return True, "paired MAEs and year coverage independently reproduced"
    elif idx < 6:
        if idx == 5 and prior_skill not in trace.get("skills", {}):
            return False, "saved skill not used"
        from collections import defaultdict

        vals = defaultdict(list)
        g, y, m, err = spec["columns"]
        for r in rows:
            vals[r[g], r[m]].append(float(r[err]))
        for st in work.glob("step-*"):
            if (
                not (st / "observations.csv").is_file()
                or not (st / "comparison.pdf").is_file()
            ):
                continue
            with (st / "observations.csv").open(encoding="utf8") as f:
                actual = list(csv.DictReader(f))
            if (
                len(actual) == len(vals)
                and {(r["group"], r["method"]) for r in actual} == set(vals)
                and all(
                    close(
                        r["mean_error"], statistics.mean(vals[r["group"], r["method"]])
                    )
                    and close(r["best_error"], min(vals[r["group"], r["method"]]))
                    and int(r["n"]) == len(vals[r["group"], r["method"]])
                    for r in actual
                )
            ):
                return True, "both aggregation definitions and every group reproduced"
    else:
        vals = [
            float(r[spec["columns"][1]]) for r in (rows[-5:] if idx == 6 else rows[:5])
        ]
        for p in work.glob("*/mcp-receipt.json"):
            receipt = json.loads(p.read_bytes())
            v = receipt.get("structuredContent") or {}
            args = json.loads((p.parent / "protocol.json").read_bytes())["arguments"]
            if (
                args.get("values") == vals
                and v.get("count") == 5
                and close(v["mean"], statistics.mean(vals))
            ):
                return True, "official SDK receipt and all five measurements checked"
    return False, "observed artifacts did not meet frozen numerical criteria"


def run(out):
    frozen = json.loads((out / "T3-frozen.json").read_bytes())
    dest = out / "T3-first"
    dest.mkdir()
    work = out / "workbench"
    cat = Catalog(work)
    results = {}

    def one(i, saved=None):
        t = frozen["tasks"][i]
        cfg = {"dataset": t["data"]}
        if saved:
            cfg["skills"] = [saved]
        if i >= 6:
            cfg["servers"] = ["research-demo"]
        try:
            s = start_research(
                dict(
                    question=t["question"],
                    mode="harness",
                    corpus_mode="provided",
                    model_profile="deepseek",
                    harness=cfg,
                    budget=frozen["budgets"],
                ),
                work,
            )
            ok, reason = verify(i, s, cat, t["data"], saved)
            result = dict(
                id=t["id"],
                ok=ok,
                reason=reason,
                session_id=s["session_id"],
                status=s["status"],
                report=s["report"],
                usage=s["usage"],
                errors=s["errors"],
                tools=s["harness"]["completed_tools"],
            )
        except Exception as exc:
            result = dict(
                id=t["id"], ok=False, reason=type(exc).__name__ + ": " + str(exc)[:280]
            )
        save(dest / (t["id"] + ".json"), result)
        print(t["id"], result["ok"], result["reason"], flush=True)
        return result

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for i, r in zip((0, 1, 2, 3, 4, 6, 7), pool.map(one, (0, 1, 2, 3, 4, 6, 7))):
            results[i] = r
    if results[4]["ok"]:
        skill = saved_skill(
            work,
            results[4]["session_id"],
            "annual-paired-method",
            "配对年度误差的时期均值和最好值评价",
        )
        key = skill["id"] + "/annual-paired-method"
        save(dest / "saved-skill.json", skill)
        results[5] = one(5, key)
    else:
        results[5] = {
            "id": "T3-6",
            "ok": False,
            "reason": "upstream skill creation had no validated result",
        }
        save(dest / "T3-6.json", results[5])
    save(
        dest / "summary.json",
        {
            "passed": sum(r["ok"] for r in results.values()),
            "total": 8,
            "items": [results[i]["id"] for i in range(8)],
        },
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--data", type=Path)
    args = p.parse_args()
    freeze(args.out, args.data) if args.data else run(args.out)
