"""Small reproducible policy comparison; verdicts come only from verified subclaims."""
import json
import time
import uuid
from pathlib import Path

from .registry import ADAPTERS
from .research import investigate


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def citation_check(study, plan):
    """Check location and exact visible excerpt, not whether a scientific inference follows."""
    metadata = _read(study / "sources.json")
    corpus = (study / "corpus.txt").read_text(encoding="utf-8-sig").splitlines()
    mapping = {row["corpus_line"]: row for row in metadata["line_map"]}
    source_ids = {row["id"] for row in metadata["sources"]}
    invalid, count = [], 0
    for block in plan.get("source_evidence", []):
        for row in block.get("excerpts", []):
            count += 1
            number = row.get("line")
            entry = mapping.get(number) if type(number) is int else None
            text = row.get("text")
            good = (entry is not None and 1 <= number <= len(corpus)
                    and entry.get("source_id") in source_ids
                    and corpus[number - 1].startswith("[" + entry["label"] + "] ")
                    and isinstance(text, str) and bool(text))
            if good:
                good = (corpus[number - 1].startswith(text) if row.get("truncated")
                        else corpus[number - 1] == text)
            if not good:
                invalid.append(number)
    return {"citation_count": count, "citations_present": count > 0,
            "citations_locatable": not invalid, "invalid_corpus_lines": invalid,
            "scope": "仅核查来源行与摘录一致；不把可定位引用等同于推论成立。"}


def score_claims(claims, expected):
    """A missing/blocked claim is unresolved, never a successful scientific rejection."""
    scores = {"correct_accept_count": 0, "false_accept_count": 0,
              "correct_reject_count": 0, "false_reject_count": 0,
              "unresolved_count": 0}
    if not claims:
        scores["unresolved_count"] = 1
    for claim in claims:
        status = claim.get("status")
        recomputed = claim.get("verification_recomputed") is True
        if status == "supported":
            key = "correct_accept_count" if expected == "supported" and recomputed else "false_accept_count"
        elif status == "mismatch" and recomputed:
            key = ("correct_reject_count" if expected == "mismatch" else
                   "false_reject_count" if expected == "supported" else "unresolved_count")
        else:
            key = "unresolved_count"
        scores[key] += 1
    return scores


def _tasks(root):
    examples = root / "examples"
    material_sources = [examples / "open_question/field_note.md",
                        examples / "open_question/review_note.md"]
    question = "材料 A 三次导热率记录的均值是否为 2.2？能否据此认定材料性能差异？"
    return [
        {"id": "materials_missing_data", "question": question,
         "sources": material_sources, "cases": (), "expected": None},
        {"id": "materials_ready", "question": question,
         "sources": material_sources, "cases": (examples / "table/mean.json",), "expected": "supported"},
        {"id": "ode_coarse", "question": "前向欧拉法在四步下的终点绝对误差是否小于等于 0.005？",
         "sources": [examples / "ode/source.md"], "cases": (examples / "ode/coarse.json",),
         "expected": "mismatch"},
        {"id": "schedule_constraint_failure", "question": "最大结束时间为 55 的留档排程是否满足协议的全部约束？",
         "sources": [examples / "jssp/source.md"], "cases": (examples / "jssp/overlap.json",),
         "expected": "mismatch"},
        {"id": "uncovered_filtering", "question": "经典线性滤波的估计误差可以怎样设计实验验证？现有题录还缺什么证据？",
         "sources": [examples / "open_question/kalman_bibliography.md"], "cases": (), "expected": None},
    ]


def _render(result):
    lines = ["# 固定顺序与可选动作流程对照", "", result["execution_label"], "",
             "两种策略使用相同问题、来源、候选协议、注册工具、provider 和预算。"
             "每项使用独立产物目录；此小样本用于路径和协议验收，不用于推断统计优势。", "",
             "工具次数包含轨迹中的动作；耗时为本机实际墙钟时间。模型次数、用量以各研究记录为准。"
             "正确接受/拒绝要求独立重新核验。没有子实验或缺证据计为未决，不能算正确拒绝。", "",
             "人工介入表示当前子主张仍需输入/外部条件；即使子实验支持，也不代表总科研问题已解决。", "",
             "| 任务 | 策略 | 路径 | 工具数 | 引用可定位/数量 | 正确接受 | 错误接受 | 正确拒绝 | 未决 | 秒 | 需介入 |", 
             "|---|---|---|---:|---|---:|---:|---:|---:|---:|---|"]
    for row in result["runs"]:
        citations = row.get("citations", {})
        relative = Path(row["study_dir"]).relative_to(Path(result["evaluation_dir"])).as_posix() if row.get("study_dir") else ""
        path = f"[报告]({relative}/research.md) · [轨迹]({relative}/trace.json)" if relative else "未生成"
        lines.append("| " + " | ".join([
            row["task"], row["policy"], path, str(row["tool_count"]),
            f"{citations.get('citations_locatable', False)}/{citations.get('citation_count', 0)}",
            str(row["correct_accept_count"]), str(row["false_accept_count"]),
            str(row["correct_reject_count"]), str(row["unresolved_count"]),
            f"{row['elapsed_seconds']:.3f}", "是" if row["human_intervention_required"] else "否",
        ]) + " |")
    lines.extend(["", "## 每项行动与停止原因", ""])
    for row in result["runs"]:
        lines.append(f"- {row['task']} / {row['policy']}：{' → '.join(row['actions']) or '无完成动作'}；停止原因：{row['stop_reason']}。")
        if row.get("error"):
            lines.append(f"  运行错误：{row['error']}")
    lines.extend(["", "引用检查只验证来源行与摘录能对应，不自动证明引文支持推论。"
                  "材料记录是合成数据，排程案例仅核验已有产物。", ""])
    return "\n".join(lines)


def evaluate(root, out, provider="offline", max_actions=16, max_experiments=2):
    root = Path(root).resolve()
    if provider not in {"offline", "deepseek", "local"}:
        raise ValueError("Unknown evaluation provider")
    if type(max_actions) is not int or not 1 <= max_actions <= 64:
        raise ValueError("max_actions must be an integer in [1, 64]")
    if type(max_experiments) is not int or not 0 <= max_experiments <= 8:
        raise ValueError("max_experiments must be an integer in [0, 8]")
    dest = Path(out).resolve() / ("evaluation-" + uuid.uuid4().hex)
    dest.mkdir(parents=True, exist_ok=False)
    rows = []
    for task in _tasks(root):
        for policy in ("fixed", "adaptive"):
            started = time.perf_counter()
            row = {"task": task["id"], "question": task["question"], "policy": policy,
                   "provider": provider, "model": None, "expected": task["expected"],
                   "tool_count": 0, "actions": [], "study_dir": None, "report": None,
                   "trace": None, "subclaims": [], "stop_reason": "not_started",
                   "human_intervention_required": True}
            try:
                run = investigate(task["question"], task["sources"], provider,
                                  dest / task["id"] / policy, cases=task["cases"], policy=policy,
                                  max_actions=max_actions, max_experiments=max_experiments)
                study = Path(run["study_dir"])
                row.update({"study_dir": str(study), "report": run["report"],
                            "trace": str(study / "trace.json")})
                plan = _read(study / "plan.json")
                trace = _read(study / "trace.json")
                claims = _read(study / "checks.json") if (study / "checks.json").is_file() else run.get("subclaims", [])
                row.update({"model": plan.get("model"), "provider": plan.get("provider", provider),
                            "tool_count": plan.get("tool_count", len(trace)),
                            "actions": [item.get("action", "unknown") for item in trace],
                            "stop_reason": plan.get("stop_reason", "unspecified"),
                            "planner_elapsed_seconds": plan.get("elapsed_seconds"),
                            "hypothesis_count": len(plan.get("hypotheses", [])),
                            "citations": citation_check(study, plan), "subclaims": claims,
                            "human_intervention_required": not claims or any(
                                c.get("status") not in {"supported", "mismatch"}
                                or c.get("verification_recomputed") is not True for c in claims)})
            except Exception as exc:
                row.update({"stop_reason": "execution_error", "error": f"{type(exc).__name__}: {exc}"})
            row["elapsed_seconds"] = time.perf_counter() - started
            row.update(score_claims(row["subclaims"], task["expected"]))
            rows.append(row)
    totals = {}
    for policy in ("fixed", "adaptive"):
        selected = [row for row in rows if row["policy"] == policy]
        keys = ("correct_accept_count", "false_accept_count", "correct_reject_count",
                "false_reject_count", "unresolved_count", "tool_count", "elapsed_seconds")
        totals[policy] = {key: sum(row[key] for row in selected) for key in keys}
    models = sorted({row["model"] for row in rows if row["model"]})
    result = {"schema_version": 1, "kind": "policy_comparison", "provider": provider,
              "execution_label": "已实跑：确定性离线策略对照；没有调用模型。" if provider == "offline" else
                                 "真实模型请求路径；每项是否成功以对应记录为准，不使用离线回退。",
              "evaluation_dir": str(dest), "report": str(dest / "evaluation.md"),
              "json": str(dest / "evaluation.json"), "models": models,
              "same_actual_model": len(models) <= 1, "registered_tools": sorted(ADAPTERS),
              "budget_per_run": {"max_actions": max_actions, "max_experiments": max_experiments},
              "runs": rows, "totals": totals,
              "all_runs_completed": all(not row.get("error") for row in rows)}
    _write(dest / "evaluation.json", result)
    with (dest / "evaluation.md").open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(_render(result))
    return result
