"""Fixed paper-reproduction stages: source -> plan -> preflight -> run -> replay.

Arbitrary source text never becomes executable code. Supported reviewed recipes
run locally; an unsupported paper still receives a complete, cited plan.
"""
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import sys
import time
from typing import TypedDict
import uuid


class ReproductionState(TypedDict, total=False):
    papers: list
    plan: dict
    preflight: dict
    execution: dict
    verification: dict
    error: str
    result: dict
    acquisition_errors: list


def save(path, value):
    temp = Path(path).with_suffix(Path(path).suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temp.replace(path)


def reproduce(question, out, *, paper_refs=(), sources=(), provider="offline", network=True,
              execute=True, progress=None, resume=None, library_path=None, continue_execution=False):
    from .graph_runtime import graph_backend
    from .paper_input import resolve_reference, extract_references
    from .reproduction_plan import make_plan, recipe_scope_gap
    from .reproduction_runner import list_recipes, run_recipe, replay_recipe
    from .planner import short_text
    if provider not in {"offline", "deepseek", "local"} or type(execute) is not bool or type(network) is not bool or type(continue_execution) is not bool:
        raise ValueError("invalid reproduction provider or execution mode")
    if resume:
        dest = Path(resume).resolve()
        request_data = json.loads((dest / "reproduction-request.json").read_text(encoding="utf-8"))
        question, provider = request_data["question"], request_data["provider"]
        paper_refs, sources = request_data["paper_refs"], request_data["sources"]
        execute, network = request_data["execute"], request_data["network"]
        library_path = request_data.get("library_path")
    else:
        dest = Path(out).resolve() / ("reproduction-" + uuid.uuid4().hex)
        dest.mkdir(parents=True)
        if len(paper_refs) > 4 or len(sources) > 8:
            raise ValueError("at most four paper references and eight supporting sources")
        save(dest / "reproduction-request.json", {"question": question, "provider": provider,
             "paper_refs": list(paper_refs), "sources": [str(Path(p).resolve()) for p in sources],
             "execute": execute, "network": network, "library_path": str(library_path) if library_path else None})
    StateGraph, START, END, SqliteSaver, graph_name = graph_backend(dest / "reproduction-checkpoints.sqlite")
    question = short_text(question, 1600, "question")
    if continue_execution:
        if not resume:
            raise ValueError("继续执行需要已有复现方案目录。")
        execute = True
    elif re.search(r"(?:不要|暂不|不必).{0,4}(?:运行|执行)|(?:只|仅).{0,6}(?:计划|方案)|plan.only|(?:do not|don't|no need to)\s+(?:run|execute)", question, re.I):
        execute = False
    started = time.perf_counter()
    trace_path = dest / "reproduction-trace.json"
    trace = json.loads(trace_path.read_text(encoding="utf-8")) if trace_path.exists() else []
    def emit(stage, status, **details):
        event = {"step": len(trace)+1, "stage": stage, "status": status,
                 "elapsed_seconds": round(time.perf_counter()-started, 3), **details}
        trace.append(event); save(trace_path, trace)
        if progress:
            progress(event)
    def node(name, fn):
        def invoke(state):
            emit(name, "running")
            try:
                result = fn(state)
                emit(name, "completed")
                return {**result, "error": ""}
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                emit(name, "failed", error=message)
                return {"error": message}
        return invoke
    def acquire(state):
        refs = list(paper_refs) or extract_references(question)
        refs += [str(p) for p in sources]
        papers, failures = [], []
        for i, ref in enumerate(dict.fromkeys(refs)):
            if ref.startswith("library:"):
                if not library_path:
                    raise ValueError("未指定文库数据库。")
                from .library import LiteratureLibrary
                record = LiteratureLibrary(Path(library_path)).get(ref.split(":",1)[1])
                if not record or not record.get("local_text_path"):
                    raise ValueError("文库条目缺少可用正文快照。")
                text = Path(record["local_text_path"]).read_text(encoding="utf-8")
                if record.get("content_sha256") and hashlib.sha256(text.encode()).hexdigest() != record["content_sha256"]:
                    raise ValueError("文库正文哈希变化，需重新导入后复现。")
                papers.append({**record, "text": text})
            else:
                try:
                    papers.append(resolve_reference(ref, dest / "papers" / str(i+1), network))
                except (ValueError,OSError) as exc:
                    failures.append(f"{ref}: {type(exc).__name__}: {exc}")
        # Only explicitly resolved public literature may go to an external model.
        if provider == "deepseek" and any(not p.get("public", False) for p in papers):
            raise ValueError("本地私人论文不能自动发送DeepSeek；请选择local/offline，或提供公开论文标识。")
        save(dest / "reproduction-sources.json", papers)
        if papers and library_path:
            from .library import LiteratureLibrary
            LiteratureLibrary(Path(library_path)).ingest(papers, collection="论文复现")
        save(dest / "acquisition-errors.json",failures)
        return {"papers": papers,"acquisition_errors":failures}
    def plan(state):
        value = make_plan(question, state.get("papers", []), dest, provider=provider, recipes=list_recipes())
        save(dest / "reproduction-plan.json", value)
        return {"plan": value}
    def preflight(state):
        value = state["plan"]
        missing = list(value.get("missing", []))+state.get("acquisition_errors",[])
        ready = value.get("status") == "ready" and bool(value.get("recipe_id"))
        recipe = next((r for r in list_recipes() if (r.get("id") or r.get("recipe_id")) == value.get("recipe_id")), None)
        scope_gap = recipe_scope_gap(question, recipe) if recipe else None
        if scope_gap:
            ready = False
            missing.append(scope_gap)
        if recipe and value.get("parameters") != recipe.get("parameters"):
            ready = False; missing.append("方案参数与审核配方不一致，需要重新制定方案。")
        if not execute:
            missing.append("本轮选择仅制定计划，不启动实验。")
        if not ready:
            missing.append("未满足审核配方与来源条件；外部论文代码尚不能自动在宿主机执行。")
        environment = {"python": sys.version, "platform": platform.platform(),
                       "executable": sys.executable, "docker_available": shutil.which("docker") is not None,
                       "execution_isolation": "reviewed local worker subprocess; not a security sandbox",
                       "arbitrary_repository_execution": False}
        result = {"ready": ready and execute, "environment": environment, "missing": list(dict.fromkeys(missing)),
                  "recipe_id": value.get("recipe_id"), "plan_sha256": hashlib.sha256((dest / "reproduction-plan.json").read_bytes()).hexdigest(),
                  "sources_sha256": hashlib.sha256((dest / "reproduction-sources.json").read_bytes()).hexdigest()}
        result["plan_artifact_hashes"]={name:hashlib.sha256((dest/name).read_bytes()).hexdigest() for name in ("plan.json","plan.md","plan.html","plan-sources.json") if (dest/name).is_file()}
        save(dest / "preflight.json", result)
        return {"preflight": result}
    def run(state):
        # Parameters are fixed by reviewed recipe, not arbitrary model-generated code.
        for filename,key in (("reproduction-plan.json","plan_sha256"),("reproduction-sources.json","sources_sha256")):
            if hashlib.sha256((dest/filename).read_bytes()).hexdigest()!=state["preflight"][key]:
                raise ValueError("冻结方案或来源在执行前发生变化。")
        for name,digest in state["preflight"].get("plan_artifact_hashes",{}).items():
            if hashlib.sha256((dest/name).read_bytes()).hexdigest()!=digest:
                raise ValueError("已排版方案在执行前发生变化。")
        result = run_recipe(state["plan"]["recipe_id"], dest / "experiments", parameters=state["plan"]["parameters"])
        save(dest / "execution.json", result)
        return {"execution": result}
    def verify(state):
        result = replay_recipe(Path(state["execution"]["run_dir"]))
        save(dest / "reproduction-verification.json", result)
        return {"verification": result}
    def report(state):
        plan_data = state.get("plan", {})
        verification = state.get("verification", {})
        status = "partial_reproduction" if verification.get("status") == "supported" else "plan_only"
        if state.get("execution") and verification.get("status") != "supported":
            status = ("subexperiment_mismatch" if verification.get("status") == "mismatch"
                      and verification.get("verification_recomputed") is True else "verification_failed")
        if state.get("error"):
            status = "blocked"
        missing = state.get("preflight", {}).get("missing", plan_data.get("missing", []))
        lines = ["# 论文实验复现报告", "", question, "", f"流程状态：{status}。", "",
                 "## 复现范围", "", str(plan_data.get("claim_boundary", "尚未确认论文与复现目标。")), "",
                 "先保存方案，之后才进行环境检查和执行。", ""]
        if (dest/"plan.html").is_file():
            lines += ["完整方案见 [排版方案](plan.html) 与 [方案Markdown](plan.md)。", ""]
        lines += ["## 固定流程", "", "获取来源 → 提取条件 → 制定计划 → 环境预检 → 基线/目标方法/消融 → 独立核验 → 报告", ""]
        if state.get("execution"):
            folder = Path(state["execution"]["run_dir"])
            relative = folder.relative_to(dest).as_posix()
            lines += ["## 实际实验与独立核验", "", "```json", json.dumps(verification, ensure_ascii=False, indent=2), "```", "",
                      f"[实验产物目录中的报告]({relative}/report.md)", ""]
            for name in ("curves.svg", "curves.png", "trajectory.svg", "plot.svg"):
                if (folder / name).is_file():
                    lines += [f"![实验曲线]({relative}/{name})", ""]
        lines += ["## 缺口与下一步", ""] + ["- " + str(m) for m in missing]
        if state.get("error"):
            lines += ["- " + state["error"]]
        if not missing and not state.get("error"):
            lines += ["- 本次只核验计划规定的子实验；完整论文其他数据集、硬件与结论仍需分别复现。"]
        lines += ["", "[阶段轨迹](reproduction-trace.json) · [环境与预检](preflight.json) · [论文快照](reproduction-sources.json)", ""]
        (dest / "research.md").write_text("\n".join(lines), encoding="utf-8")
        from .reproduction_report import render_reproduction_report
        (dest/"report.html").write_text(render_reproduction_report(dest,question,plan_data,state.get("execution"),verification,status,missing),encoding="utf-8")
        result = {"schema_version": 1, "study_dir": str(dest), "report": str(dest / "research.md"),
                  "plan": plan_data, "plan_html": str(dest / "plan.html") if (dest/"plan.html").is_file() else None, "status": status,
                  "scientific_status": {"partial_reproduction":"limited_subexperiment_supported",
                                        "subexperiment_mismatch":"limited_subexperiment_mismatch"}.get(status,"pending_verification"),
                  "graph": graph_name,
                  "provider": provider, "paper_count": len(state.get("papers", [])),
                  "execution": state.get("execution"), "verification": verification,
                  "stop_reason": state.get("error") or verification.get("reason") or "; ".join(map(str, missing)) or "限定子实验已完成并独立核验；完整论文复现尚未声明完成。",
                  "trace": str(trace_path), "checkpoint": str(dest / "reproduction-checkpoints.sqlite"),"report_html":str(dest/"report.html")}
        save(dest / "reproduction-result.json", result)
        return {"result": result}
    builder = StateGraph(ReproductionState)
    for name, fn in (("acquire",acquire),("make_plan",plan),("check_environment",preflight),("execute",run),("verify",verify),("report",report)):
        builder.add_node(name, node(name,fn))
    builder.add_edge(START,"acquire")
    for source, target in (("acquire","make_plan"),("make_plan","check_environment"),("execute","verify"),("verify","report")):
        builder.add_conditional_edges(source, lambda s,target=target: "report" if s.get("error") else target)
    builder.add_conditional_edges("check_environment",lambda s:"execute" if not s.get("error") and s["preflight"]["ready"] else "report")
    builder.add_edge("report",END)
    config={"configurable":{"thread_id":dest.name},"recursion_limit":20}
    with SqliteSaver.from_conn_string(str(dest / "reproduction-checkpoints.sqlite")) as saver:
        app=builder.compile(checkpointer=saver)
        prior=app.get_state(config) if resume else None
        if prior and not prior.next and prior.values.get("result"):
            if not continue_execution or prior.values.get("execution"):
                return prior.values["result"]
            if prior.values.get("plan", {}).get("status") != "ready":
                raise ValueError("已有方案缺少执行条件，需补充证据后新建方案。")
            frozen=prior.values.get("preflight", {})
            for filename,key in (("reproduction-plan.json","plan_sha256"),("reproduction-sources.json","sources_sha256")):
                if hashlib.sha256((dest/filename).read_bytes()).hexdigest()!=frozen.get(key):
                    raise ValueError("已冻结的方案或来源发生变化；禁止按旧检查点执行。")
            for name,digest in frozen.get("plan_artifact_hashes",{}).items():
                if hashlib.sha256((dest/name).read_bytes()).hexdigest()!=digest:
                    raise ValueError("已冻结的排版方案发生变化；禁止按旧检查点执行。")
            save(dest / "execution-authorization.json", {"action":"continue_frozen_plan", "plan_sha256":frozen["plan_sha256"], "initial_execute":request_data["execute"],"continue_execution":True})
            save(dest/("result-before-execution-"+uuid.uuid4().hex[:8]+".json"),prior.values["result"])
            app.update_state(config,{"error":""},as_node="make_plan")
        state=app.invoke(None if resume else {},config)
    if "result" not in state:
        raise RuntimeError("复现报告未完成，查看阶段轨迹。")
    return state["result"]
