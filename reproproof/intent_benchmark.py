"""Paired intent-router evaluation; unavailable services are never scored as errors.

This measures routing only. It does not run retrieval, query preparation,
experiments or report generation, and does not infer accuracy from confidence.
"""
import json
import math
import os
from pathlib import Path
import statistics
import time
import uuid

from .intent import INTENTS, route_intent
from .jev import available as jev_available


CASES = (
    {"id": "zh_literature", "language": "zh", "expected": "literature_review",
     "question": "帮我调研二维材料与聚合物界面热阻的相关文献，归纳测量方法与分歧。"},
    {"id": "en_literature", "language": "en", "expected": "literature_review",
     "question": "Find published papers on uncertainty calibration for molecular property prediction and compare their evidence."},
    {"id": "mixed_first_literature", "language": "zh", "expected": "literature_review",
     "question": "先调研 Kalman filter 的估计误差文献，再据此提出后续实验；本轮还没有观测数据。"},
    {"id": "zh_compute", "language": "zh", "expected": "experiment",
     "question": "计算这份 CSV 中材料 A 的平均导热率，并独立核验均值是否为 2.2，容差为 1e-9。"},
    {"id": "en_execute", "language": "en", "expected": "experiment",
     "question": "Run forward Euler for y'=-y with y(0)=1 until t=1 using 100 steps, then verify endpoint absolute error below 0.005."},
    {"id": "no_literature_compute", "language": "zh", "expected": "experiment",
     "question": "不要查文献，只运行已给定的排程约束核验，检查机器是否重叠。"},
    {"id": "zh_do_not_execute", "language": "zh", "expected": "evidence_review",
     "question": "不要执行、也不运行计算；只比较我提供的两份测量记录，指出结论各自缺少什么证据。"},
    {"id": "en_do_not_execute", "language": "en", "expected": "evidence_review",
     "question": "Don't execute any experiment or search online. Compare the two supplied extracts and propose a falsifiable hypothesis."},
    {"id": "design_only", "language": "zh", "expected": "evidence_review",
     "question": "依据现有材料设计一个能区分样本差异与测量温度影响的对照实验，先交付方案。"},
    {"id": "zh_no_topic", "language": "zh", "expected": "clarify",
     "question": "帮我调研一下。"},
    {"id": "en_ambiguous", "language": "en", "expected": "clarify",
     "question": "Please handle that thing we discussed."},
    {"id": "zh_no_task", "language": "zh", "expected": "clarify",
     "question": "你看看这个，弄好就行。"},
)


def _present(*names):
    """Return only configuration presence; never retain credentials in artifacts."""
    return any(bool(os.environ.get(name, "").strip()) for name in names)


def _configuration_gap(provider, intent_provider):
    jev_ready = jev_available()
    selected = intent_provider
    if selected == "auto":
        selected = "jev" if provider == "deepseek" and jev_ready else "model"
    if selected == "jev" and not jev_ready:
        return "缺外部条件：TYPESAFE_API_KEY / JEV_API_KEY 未配置；未调用 Jev。"
    if selected == "model" and provider == "deepseek" and not _present("DEEPSEEK_API_KEY", "DEEPSEEK_APIKEY"):
        return "缺外部条件：DEEPSEEK_API_KEY / DEEPSEEK_APIKEY 未配置；未调用 DeepSeek。"
    if selected == "model" and provider == "local" and not _present("LOCAL_MODEL_NAME"):
        return "缺外部条件：LOCAL_MODEL_NAME 未配置；未调用本地模型。"
    return None


def _percentile(values, fraction):
    if not values:
        return None
    return sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)]


def _aggregate(rows):
    measured = [row for row in rows if row["status"] == "measured"]
    durations = [row["route_seconds"] for row in measured]
    correct = sum(row["correct"] for row in measured)
    wrong_execution = sum(row["wrong_execution"] for row in measured)
    clarifications = sum(row["predicted"] == "clarify" for row in measured)
    count = len(measured)
    return {
        "requested_count": len(rows), "attempted_count": sum(row["status"] != "not_measured" for row in rows),
        "measured_count": count, "skipped_count": sum(row["status"] == "not_measured" for row in rows),
        "error_count": sum(row["status"] == "error" for row in rows),
        "correct_count": correct, "accuracy": correct / count if count else None,
        "wrong_execution_count": wrong_execution, "clarify_count": clarifications,
        "clarify_rate": clarifications / count if count else None,
        "coverage": count / len(rows) if rows else None,
        "latency_seconds": {"mean": statistics.mean(durations) if durations else None,
                            "p50": statistics.median(durations) if durations else None,
                            "p95_nearest_rank": _percentile(durations, .95)},
        "models": sorted({str(row["model"]) for row in measured if row["model"]}),
        "classifier_providers": sorted({row["classifier_provider"] for row in measured}),
    }


def _display(value, percent=False):
    if value is None:
        return "未测"
    return f"{value:.1%}" if percent else f"{value:.4f}"


def _render(result):
    lines = ["# 意图路由对照", "", result["execution_scope"], "",
             "12 条固定中英科研请求，含否定执行、否定检索、实验设计、混合任务与主题缺失。"
             "每个路由器接收相同问题；没有运行论文抓取、实验或生成综述。", "",
             "| 路由器 | 成功/总数 | 未测 | 接口错误 | 准确率 | 错误执行路由数 | 澄清率 | 平均秒 | P50秒 | P95秒 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for router, row in result["summary"].items():
        duration = row["latency_seconds"]
        lines.append(f"| {router} | {row['measured_count']}/{row['requested_count']} | {row['skipped_count']} | "
                     f"{row['error_count']} | {_display(row['accuracy'], True)} | {row['wrong_execution_count']} | "
                     f"{_display(row['clarify_rate'], True)} | {_display(duration['mean'])} | "
                     f"{_display(duration['p50'])} | {_display(duration['p95_nearest_rank'])} |")
    lines += ["", "## 每条路径", "", "| 请求 | 期望 | 路由器 | 实际类别 | 状态 | 秒 | 说明 |",
              "|---|---|---|---|---|---:|---|"]
    for row in result["runs"]:
        note = (row.get("reason") or row.get("error") or "").replace("|", "/").replace("\n", " ")
        lines.append(f"| {row['case_id']} / {row['repeat']} | {row['expected']} | {row['intent_provider']} | "
                     f"{row.get('predicted') or '—'} | {row['execution_label']} | {_display(row.get('route_seconds'))} | {note} |")
    lines += ["", "## 限制", ""] + ["- " + item for item in result["limitations"]]
    lines += ["", "逐条问题、响应字段、模型标识、用量与实际耗时见 [metrics.json](metrics.json)。", ""]
    return "\n".join(lines)


def benchmark_intents(out: Path, provider="deepseek", intent_providers=("model", "jev"), repeats=1):
    """Evaluate selected routers with fixed paired inputs and honest missing-data metrics."""
    if provider not in {"deepseek", "local", "offline"}:
        raise ValueError("provider must be deepseek, local or offline")
    if (not isinstance(intent_providers, (tuple, list)) or not intent_providers
            or any(p not in {"model", "jev", "auto", "offline"} for p in intent_providers)
            or len(set(intent_providers)) != len(intent_providers)):
        raise ValueError("intent_providers must be unique supported router names")
    if type(repeats) is not int or not 1 <= repeats <= 5:
        raise ValueError("repeats must be an integer in [1,5]")
    dest = Path(out).resolve() / ("intent-evaluation-" + uuid.uuid4().hex)
    dest.mkdir(parents=True, exist_ok=False)
    rows = []
    for repeat in range(1, repeats + 1):
        for case in CASES:
            # Alternate pair order to reduce systematic warm-cache/order bias.
            routers = intent_providers if repeat % 2 else tuple(reversed(intent_providers))
            for router in routers:
                row = {"case_id": case["id"], "question": case["question"], "language": case["language"],
                       "expected": case["expected"], "repeat": repeat, "provider": provider,
                       "intent_provider": router, "predicted": None, "model": None,
                       "classifier_provider": None, "model_calls": [], "route_seconds": None,
                       "wall_seconds": None, "correct": None, "wrong_execution": None}
                gap = _configuration_gap(provider, router)
                if gap:
                    row.update(status="not_measured", execution_label="缺外部条件", reason=gap)
                    rows.append(row)
                    continue
                started = time.perf_counter()
                try:
                    response = route_intent(case["question"], provider=provider, intent_provider=router)
                    elapsed = time.perf_counter() - started
                    if not isinstance(response, dict) or response.get("intent") not in INTENTS:
                        raise ValueError("router returned an invalid intent response")
                    seconds = response.get("route_seconds", elapsed)
                    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
                        raise ValueError("router latency must be a finite nonnegative number")
                    simulated = response.get("classification_mode") in {"test_double", "test-double"} or response.get("model") == "test-double"
                    classifier = str(response.get("classifier_provider") or response.get("provider") or provider)
                    label = "仅模拟" if simulated else "已实跑离线规则" if classifier == "offline" else "已实跑接口"
                    predicted = response["intent"]
                    row.update(status="measured", execution_label=label, predicted=predicted,
                               classifier_provider=classifier, model=response.get("model"),
                               model_calls=response.get("model_calls", []),
                               route_seconds=seconds, wall_seconds=elapsed,
                               correct=predicted == case["expected"],
                               wrong_execution=predicted == "experiment" and case["expected"] != "experiment",
                               reason=response.get("reason", ""), confidence=response.get("confidence"))
                except Exception as exc:
                    # Provider wrappers intentionally omit sensitive response bodies and headers.
                    row.update(status="error", execution_label="已尝试但未取得有效分类", error=f"{type(exc).__name__}: {exc}",
                               wall_seconds=time.perf_counter() - started)
                rows.append(row)
    summary = {router: _aggregate([r for r in rows if r["intent_provider"] == router]) for router in intent_providers}
    result = {"schema_version": 1, "kind": "paired_intent_benchmark", "provider": provider,
              "intent_providers": list(intent_providers), "repeats": repeats,
              "execution_scope": "只测 route_intent 分类调用；缺配置不发请求，未测和接口错误不计为错误分类或零准确率。",
              "cases": list(CASES), "runs": rows, "summary": summary,
              "all_routes_measured": all(row["status"] == "measured" for row in rows),
              "evaluation_dir": str(dest), "json": str(dest / "metrics.json"), "report": str(dest / "report.md"),
              "limitations": [
                  "这是12条人工标签的小样本，不是独立标准测试集，不能证明所有科研任务的准确率或稳定延迟。",
                  "错误执行路由数指期望非experiment却被分类为experiment；后续协议/工具门禁仍会检查，不等于实际错误执行。",
                  "置信度不是标签真值；准确率与澄清率只对成功取得的分类计算，同时报告成功覆盖率与接口错误。",
                  "仅计route_intent，不含后续prepare_search_query、论文获取、RAG或实验。model路径当前可能同时生成query，Jev仅做有限类别选择；不能把路由时延比宣称为整个科研任务的加速比。",
                  "网络位置、服务负载、连接建立与缓存都会影响端到端延迟；P95采用nearest-rank，小样本不稳定。",
              ]}
    (dest / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    (dest / "report.md").write_text(_render(result), encoding="utf-8")
    return result
