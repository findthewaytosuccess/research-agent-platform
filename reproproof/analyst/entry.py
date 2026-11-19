"""CLI and loopback workbench adapters for the shared research service."""

import json
from pathlib import Path
import re
import uuid


def arguments(commands):
    start = commands.add_parser("research-deep", help="模型驱动的深度研究与检索对照实验")
    start.add_argument("--request", type=Path)
    start.add_argument("--question")
    start.add_argument("--model-profile", choices=("local", "deepseek"))
    start.add_argument("--material", action="append", default=[])
    start.add_argument("--corpus")
    start.add_argument("--dataset")
    start.add_argument("--mode", choices=("research", "research_and_pilot","harness"), default="research")
    start.add_argument("--input-table", help="Registered CSV ID")
    start.add_argument("--corpus-mode", choices=("provided", "online", "hybrid"))
    follow = commands.add_parser("research-followup")
    follow.add_argument("--session", required=True)
    follow.add_argument("--instruction", required=True)
    follow.add_argument("--material", action="append", default=[])
    follow.add_argument("--select")
    follow.add_argument("--budget", type=json.loads)
    follow.add_argument("--mode", choices=("research", "research_and_pilot","harness"))
    follow.add_argument("--scope", type=json.loads)
    result = commands.add_parser("research-result")
    result.add_argument("--session", required=True)
    result.add_argument("--export", type=Path)
    for p in (start, follow, result):
        p.add_argument("--out", type=Path, default=Path("runs"), help="研究库根目录")


def command(a):
    from . import service

    if a.command == "research-deep":
        req = (
            service.load(a.request)
            if a.request
            else dict(
                question=a.question,
                model_profile=a.model_profile,
                materials=a.material,
                corpus_ref=a.corpus,
                corpus_mode=a.corpus_mode or ("provided" if a.material or a.corpus else "online"),
                mode=a.mode,
                pilot_dataset=a.dataset,
                harness={"dataset":a.input_table} if a.input_table else {},
            )
        )
        r = service.start_research(req, a.out)
    elif a.command == "research-followup":
        r = service.continue_research(
            a.out,
            a.session,
            a.instruction,
            a.material,
            budget=a.budget,
            selected=a.select,
            mode=a.mode,
            scope=a.scope,
        )
    else:
        r = service.get_research(a.out, a.session)
        if a.export:
            with a.export.open("xb") as f:
                f.write(service.export_research(a.out, a.session))
    return {k: r[k] for k in ("session_id", "revision", "status", "report", "errors", "usage")}, int(
        r["status"] != "completed"
    )


def get(handler, route):
    from . import service

    s = handler.server
    try:
        if route == "/deep-research":
            return handler.send_content(
                200,
                (Path(__file__).parents[1] / "static/deep.html").read_text(encoding="utf8"),
                "text/html; charset=utf-8",
            )
        if route == "/api/deep/library":
            refs = [
                {"id": "library:" + v["id"], "title": v["title"], "public": v.get("public", False)}
                for v in s.library.list()
            ]
            dataset = s.out / "benchmarks/scifact"
            return handler.send_content(200, dict(papers=refs, has_pilot=(dataset / "qrels.json").is_file()))
        artifact = re.fullmatch(r"/api/deep/([a-f0-9]{32})/experiment/(step-\d{2,3})/(method-spec\.json|code-submission\.json|review-findings\.json|run-spec\.json|project\.zip|task-result\.json|comparison\.pdf|comparison\.png|comparison\.svg|predictions\.csv|observations\.csv|metrics\.csv|predict\.py|observation\.json|protocol\.json|verification\.json)",route)
        if artifact:
            sid,step,name=artifact.groups()
            state=service.get_research(s.out,sid)
            from urllib.parse import parse_qs,urlsplit
            rev=parse_qs(urlsplit(handler.path).query).get('revision',[None])[0]
            if rev:
                if not re.fullmatch('rev-[a-f0-9]{12}',rev):raise ValueError('Invalid revision')
                state=service.load(service._root(s.out,sid)/rev/'research_summary.json')
            if not any(a.get("folder")==step and a.get("status")=="observed" for a in state.get("harness",{}).get("actions",[])):
                raise ValueError("Unknown experiment step")
            base=Path(state["report"]).parent/"experiment"/step
            path=(base/"runtime"/name if name=="verification.json" else base/name).resolve(strict=True)
            if not path.is_relative_to(base.resolve()):raise ValueError("Invalid experiment artifact")
            kinds={".zip":"application/zip",".pdf":"application/pdf",".png":"image/png",".svg":"image/svg+xml",".csv":"text/csv; charset=utf-8",".py":"text/plain; charset=utf-8",".json":"application/json; charset=utf-8"}
            return handler.send_content(200,path.read_bytes(),kinds[path.suffix])
        match = re.fullmatch(r"/api/deep/([a-f0-9]{32})/(state|export|figure)", route)
        if not match:
            raise ValueError("Unknown session URL")
        sid, what = match.groups()
        state = service.get_research(s.out, sid)
        from urllib.parse import urlsplit,parse_qs
        revision=parse_qs(urlsplit(handler.path).query).get("revision",[None])[0]
        if revision is not None:
            if not re.fullmatch("rev-[0-9a-f]{12}",revision):raise ValueError("Invalid revision")
            state=service.load(service._root(s.out,sid)/revision/"research_summary.json")
        if what == "export":
            return handler.send_content(200, service.export_research(s.out, sid, revision), "application/zip")
        if what == "figure":
            path = Path(state["pilot"]["figure"]).resolve()
            if not path.is_relative_to(service._root(s.out, sid)):
                raise ValueError("Invalid figure path")
            return handler.send_content(200, path.read_bytes(), "image/png")
        return handler.send_content(200, state)
    except (ValueError, KeyError, TypeError, OSError):
        return handler.send_content(404, {"error": "研究记录或产物不存在"})


def post(handler, value):
    from . import service

    s = handler.server
    if not isinstance(value, dict) or set(value) - {
        "request",
        "session",
        "instruction",
        "material",
        "selected",
        "budget",
        "scope",
        "mode",
    }:
        raise ValueError("无效深度研究请求")
    continuing = "session" in value
    if continuing:
        sid = value["session"]
        service.get_research(s.out, sid)
        refs = value.get("material", [])
    else:
        req = dict(value["request"])
        if "conversation_state" in req:raise ValueError("对话状态由绑定会话生成")
        if "pilot_dataset" in req:
            raise ValueError("界面只使用已登记实验数据")
        if req.get("mode") in {"research_and_pilot","harness"} and (s.out / "benchmarks/scifact/qrels.json").exists():
            req["pilot_dataset"] = str(s.out / "benchmarks/scifact")
        req = service.request(service.configured(req, s.out))
        refs = req["materials"]
        sid = uuid.uuid4().hex
    if not isinstance(refs, list) or any(
        not isinstance(v, str) or not v.startswith("library:") for v in refs
    ):
        raise ValueError("请选择工作台文库记录")
    if not continuing:
        service._sources(req, s.out)  # Validate privacy before scheduling a model.
    jid = uuid.uuid4().hex
    with s.lock:
        if sum(v["status"] in ("running", "queued") for v in s.jobs.values()) >= 8:
            return handler.send_content(429, {"error": "研究队列已满"})
        import time

        s.jobs[jid] = dict(
            id=jid, status="queued", started=time.monotonic(), message="等待研究", session_id=sid, cancel_requested=False
        )

    def update(**data):
        with s.lock:
            s.jobs[jid].update(data)

    def work():
        def progress(a):
            update(message=str(a["subquestion"]) + " · " + str(a["expected"]), progress=a)

        try:
            with s.lock:
                if s.jobs[jid].get("cancel_requested"):
                    s.jobs[jid].update(status="failed",message="已在启动前取消",finished=time.monotonic())
                    return
                s.jobs[jid].update(status="running",message="分解研究问题与资料范围")
            if continuing:
                r = service.continue_research(
                    s.out,
                    sid,
                    value.get("instruction", ""),
                    refs,
                    selected=value.get("selected"),
                    budget=value.get("budget"),
                    scope=value.get("scope"),
                    mode=value.get("mode"),
                    progress=progress,
                )
            else:
                r = service.start_research(req, s.out, progress=progress, session_id=sid)
            update(status="completed", message=r["status"], finished=time.monotonic())
        except Exception as e:
            update(status="failed", message="研究未完成 · " + type(e).__name__, finished=time.monotonic())

    s.executor.submit(work)
    return handler.send_content(202, dict(id=jid, session_id=sid, status="queued"))
