"""Reproducible, entirely local evidence-driven branches using bundled examples."""
import json
from pathlib import Path
import shutil
import time
import uuid

from .research import investigate, save_text, write_data


MATERIAL_QUESTION = "材料 A 的三次导热率记录均值是否为 2.2？比较材料性能还缺哪些实验条件与证据？"


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def demonstrate(root, out) -> dict:
    """Run ten independent studies and save a navigable evidence index.

    Missing-data, ready and malformed-data branches share exactly the same
    research question and two source notes. Only protocol/data readiness differs.
    No network or model service is used and failed runs never receive fake receipts.
    """
    root, out = Path(root).resolve(), Path(out).resolve()
    dest = out / ("demo-v2-" + uuid.uuid4().hex)
    dest.mkdir(parents=True, exist_ok=False)
    examples = root / "examples"
    notes = examples / "open_question"
    sources = [notes / "field_note.md", notes / "review_note.md"]

    def fixture(name, *, malformed=False, wrong_mode=False):
        folder = dest / "fixtures" / name
        folder.mkdir(parents=True, exist_ok=False)
        protocol = _load(examples / "table/mean.json")
        if wrong_mode:
            protocol["mode"] = "audit"
        write_data(folder / "mean.json", protocol)
        shutil.copyfile(examples / "table/protocol.md", folder / "protocol.md")
        if malformed:
            save_text(folder / "measurements.csv", "material,run,conductivity\nA,1,not-a-number\n")
        elif wrong_mode:
            shutil.copyfile(examples / "table/measurements.csv", folder / "measurements.csv")
        return folder / "mean.json"

    missing = fixture("missing-data")
    malformed = fixture("failed-execution", malformed=True)
    wrong_mode = fixture("protocol-mismatch", wrong_mode=True)
    scenarios = [
        ("missing_data", MATERIAL_QUESTION, sources, [missing]),
        ("ready", MATERIAL_QUESTION, sources, [examples / "table/mean.json"]),
        ("failed_execution", MATERIAL_QUESTION, sources, [malformed]),
        ("ode_fine", "前向欧拉法 100 步的终点误差能否满足给定容限？", [examples / "ode/source.md"], [examples / "ode/pass.json"]),
        ("ode_coarse", "前向欧拉法 4 步的终点误差能否满足同一容限？", [examples / "ode/source.md"], [examples / "ode/coarse.json"]),
        ("jssp_valid", "留档排程是否满足工序与机器约束且工期为 55？", [examples / "jssp/source.md"], [examples / "jssp/pass.json"]),
        ("jssp_overlap", "最大结束时间为 55 是否足以证明留档排程可行？", [examples / "jssp/source.md"], [examples / "jssp/overlap.json"]),
        ("kalman", "经典线性滤波中的估计误差可以怎样设计实验验证？仅有题录还缺哪些证据？", [notes / "kalman_bibliography.md", notes / "kalman_design.md"], []),
        ("unknown_adapter", "仅有经典线性滤波题录时，还需哪些方法和数据才能运行估计误差实验？", [notes / "kalman_bibliography.md"], [notes / "unsupported.json"]),
        ("protocol_mismatch", MATERIAL_QUESTION, sources, [wrong_mode]),
    ]
    branches = {}
    started = time.perf_counter()
    for name, question, material_paths, cases in scenarios:
        tick = time.perf_counter()
        try:
            study = investigate(question, material_paths, "offline", dest / "studies",
                                cases=cases, max_actions=16, max_experiments=2)
            folder = Path(study["study_dir"])
            plan, trace = _load(folder / "plan.json"), _load(folder / "trace.json")
            bundles = []
            for subclaim in study["subclaims"]:
                bundle = folder / subclaim["bundle"]
                artifacts = {filename: str(bundle / filename) for filename in
                             ("protocol.json", "observation.json", "verification.json", "receipt.json",
                              "manifest.json", "trace.json", "report.md") if (bundle / filename).is_file()}
                bundles.append({"status": subclaim["status"],
                                "verification_recomputed": subclaim["verification_recomputed"],
                                "metrics": subclaim.get("metrics", {}), "artifacts": artifacts})
            branches[name] = {
                "execution_label": "已实跑（离线确定性策略）", "provider": "offline", "model": None,
                "question": question, "sources": [str(p) for p in material_paths],
                "study_dir": str(folder), "report": str(folder / "research.md"),
                "trace": str(folder / "trace.json"), "plan": str(folder / "plan.json"),
                "checks": str(folder / "checks.json"),
                "actions": [event["action"] for event in trace],
                "tool_count": len(trace), "errors": plan.get("errors", []),
                "hypothesis_count": len(plan.get("hypotheses", [])),
                "cited_labels": [row["excerpts"][0]["text"].split("]", 1)[0].lstrip("[")
                                 for row in plan.get("source_evidence", [])],
                "stop_reason": study["stop_reason"], "bundles": bundles,
                "elapsed_seconds": time.perf_counter() - tick,
            }
        except Exception as exc:
            branches[name] = {"execution_label": "已实跑但流程异常", "error": f"{type(exc).__name__}: {exc}",
                              "elapsed_seconds": time.perf_counter() - tick}

    def no_execution(name):
        branch = branches[name]
        return ("error" not in branch and "execute" not in branch["actions"]
                and not branch["bundles"] and not branch["errors"])

    def verified(name, status):
        branch = branches[name]
        return ("error" not in branch and not branch["errors"] and len(branch["bundles"]) == 1
                and branch["bundles"][0]["status"] == status
                and branch["bundles"][0]["verification_recomputed"])

    failed = branches["failed_execution"]
    assertions = {
        "missing_data_stops_without_execution": no_execution("missing_data"),
        "ready_is_independently_supported": verified("ready", "supported"),
        "failed_execution_is_blocked_not_verified": (
            "error" not in failed and not failed["errors"] and len(failed["bundles"]) == 1
            and failed["bundles"][0]["status"] == "blocked"
            and not failed["bundles"][0]["verification_recomputed"]
            and "execute" in failed["actions"] and "verify" in failed["actions"]
            and "receipt.json" not in failed["bundles"][0]["artifacts"]),
        "ode_fine_supported": verified("ode_fine", "supported"),
        "ode_coarse_mismatch": verified("ode_coarse", "mismatch"),
        "jssp_valid_supported": verified("jssp_valid", "supported"),
        "jssp_overlap_mismatch": verified("jssp_overlap", "mismatch"),
        "unknown_adapter_stops_without_execution": no_execution("unknown_adapter"),
        "protocol_mismatch_stops_without_execution": no_execution("protocol_mismatch"),
        "kalman_has_hypothesis_without_execution": no_execution("kalman") and branches["kalman"].get("hypothesis_count", 0) > 0,
        "same_material_question_and_sources": all(branches[n].get("question") == MATERIAL_QUESTION
                                                  and branches[n].get("sources") == [str(p) for p in sources]
                                                  for n in ("missing_data", "ready", "failed_execution")),
        "material_cites_both_documents": all(any(label.startswith(sid + ":") for label in branches["ready"].get("cited_labels", []))
                                             for sid in ("S1", "S2")),
    }
    if assertions["jssp_valid_supported"] and assertions["jssp_overlap_mismatch"]:
        assertions["same_scalar_different_constraints"] = (
            branches["jssp_valid"]["bundles"][0]["metrics"]["max_end"] ==
            branches["jssp_overlap"]["bundles"][0]["metrics"]["max_end"] == 55)
    else:
        assertions["same_scalar_different_constraints"] = False
    result = {"schema_version": 2, "branch_demo_ok": all(assertions.values()),
              "demo_dir": str(dest), "index": str(dest / "demo-index.md"),
              "index_json": str(dest / "demo-index.json"), "assertions": assertions,
              "provider": "offline", "model": None, "network_used": False,
              "execution_label": "已实跑；策略为离线确定性基线，未调用模型。",
              "elapsed_seconds": time.perf_counter() - started, "branches": branches}
    write_data(dest / "demo-index.json", result)

    def link(label, path):
        return f"[{label}]({Path(path).relative_to(dest).as_posix()})"

    lines = ["# 证据驱动分支演示：本机实跑索引", "",
             "本页每个分支均从新版研究入口运行，最多 16 次工具动作、2 次实验。策略为离线确定性基线；没有模拟模型或网络请求。",
             "", f"自动验收：{'全部通过' if result['branch_demo_ok'] else '存在失败，查看断言'}。", "",
             "材料不足、条件齐全与执行失败三条分支使用相同问题和两份材料，仅改变协议和数据的就绪状态。",
             "材料数值来自合成教学数据；实际运行的是计算与核验，没有发生物理材料测量。", "",
             "| 分支 | 运行/判定 | 工具次数 | 证据入口 |", "|---|---|---:|---|"]
    for name, branch in branches.items():
        if "error" in branch:
            lines.append(f"| {name} | 流程异常：{branch['error']} | — | 无完成报告 |")
            continue
        verdict = ", ".join(bundle["status"] for bundle in branch["bundles"]) or "停止执行，交付计划"
        lines.append(f"| {name} | 已实跑：{verdict} | {branch['tool_count']} | "
                     + " · ".join(link(label, branch[key]) for label, key in (("研究报告", "report"), ("完整轨迹", "trace"), ("计划", "plan"))) + " |")
    lines.extend(["", "## 完整实验包与停止原因", ""])
    for name, branch in branches.items():
        lines.extend([f"### {name}", ""])
        if "error" in branch:
            lines.extend([branch["error"], ""])
            continue
        lines.extend(["动作顺序：" + " → ".join(branch["actions"]), "", "停止原因：" + branch["stop_reason"], ""])
        for bundle in branch["bundles"]:
            lines.extend([f"判定：{bundle['status']}；独立重算：{bundle['verification_recomputed']}。", "",
                          " · ".join(link(filename, path) for filename, path in bundle["artifacts"].items()), ""])
            if "receipt.json" not in bundle["artifacts"]:
                lines.extend(["本次执行受阻，没有生成成功实验回执；失败事实、原因和输入快照见 manifest.json、trace.json 与 protocol.json。", ""])
        if not branch["bundles"]:
            lines.extend(["没有执行实验，因此没有实验回执；研究计划与完整决策轨迹记录了补证要求。", ""])
    lines.extend(["## 验收断言", "", "```json", json.dumps(assertions, ensure_ascii=False, indent=2), "```", "",
                  "## 验证范围", "", "- 已实跑：本页全部离线研究、CSV/ODE 计算、排程审计及独立重放。",
                  "- 仅模拟：本命令没有模拟模型；模型工具协议替身属于另行运行的测试与对照。",
                  "- 缺外部条件：真实 DeepSeek/Qwen 联调需相应密钥或本地模型服务，本命令未声称完成。", ""])
    save_text(dest / "demo-index.md", "\n".join(lines))
    return result
