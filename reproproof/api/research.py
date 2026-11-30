"""深度研究 FastAPI routes."""

import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..analyst import service
from ..web import STATIC_DIR
from . import models
from .common import Workspace, file_responses, reply

router = APIRouter(tags=["深度研究"])


@router.post("/api/reproduction/continue", status_code=202)
def continue_reproduction(server: Workspace, payload: models.ReproductionContinuation):
    value = payload.model_dump(exclude_unset=True)
    if set(value) - {"study_dir", "chat_id"} or not isinstance(value.get("study_dir"), str):
        raise ValueError("需要已有复现方案目录。")
    folder = Path(value["study_dir"]).resolve()
    if not folder.is_relative_to(server.out) or not (folder / "reproduction-request.json").is_file():
        raise ValueError("复现方案不属于当前工作区。")
    with server.lock:
        if any(j["status"] in {"queued", "running"} for j in server.jobs.values()):
            return reply(409, {"error": "请等待当前研究完成后再继续方案。"})
        chat_id = value.get("chat_id") or server.chat_store.create("继续论文复现")["id"]
        if not server.chat_store.get(chat_id):
            raise ValueError("会话不存在。")
        job_id = uuid.uuid4().hex
        server.chat_store.append(chat_id, "user", "按已冻结方案执行复现")
        message = server.chat_store.append(chat_id, "assistant", "", job_id=job_id, status="pending")
        server.jobs[job_id] = {
            "id": job_id,
            "chat_id": chat_id,
            "status": "queued",
            "message": "正在核对冻结方案…",
            "started": time.monotonic(),
        }
        arguments = {
            "resume_reproduction": str(folder),
            "chat_id": chat_id,
            "assistant_message_id": message["id"],
        }
    server.executor.submit(server.execute_job, job_id, arguments)
    return reply(202, {"id": job_id, "status": "queued", "chat_id": chat_id})


@router.get("/deep-research", include_in_schema=False)
def research_page():
    return reply(200, (STATIC_DIR / "deep.html").read_bytes(), "text/html; charset=utf-8")


@router.get("/api/deep/library")
def research_library(server: Workspace):
    refs = [
        {"id": "library:" + v["id"], "title": v["title"], "public": v.get("public", False)}
        for v in server.library.list()
    ]
    dataset = server.out / "benchmarks/scifact"
    return reply(200, dict(papers=refs, has_pilot=(dataset / "qrels.json").is_file()))


def study_state(server, sid, revision):
    try:
        if revision is None:
            result=service.get_research(server.out,sid)
        else:
            if not re.fullmatch("rev-[0-9a-f]{12}",revision):raise ValueError("Invalid revision")
            result=service.load(service._root(server.out,sid)/revision/"research_summary.json")
        return service.result_view(result) if revision is not None else result
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(404, "研究记录或产物不存在")


@router.get("/api/deep/{sid}/state")
def research_state(server: Workspace, sid: str, revision: str | None = None):
    state = study_state(server, sid, revision)
    try:
        return state
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(404, "研究记录或产物不存在")


@router.get("/api/deep/{sid}/export", response_class=Response, responses=file_responses("application/zip"))
def research_export(server: Workspace, sid: str, revision: str | None = None):
    state = study_state(server, sid, revision)
    try:
        return reply(200, service.export_research(server.out, sid, state["revision"]), "application/zip")
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(404, "研究记录或产物不存在")


@router.get("/api/deep/{sid}/figure", response_class=Response, responses=file_responses("image/png"))
def research_figure(server: Workspace, sid: str, revision: str | None = None):
    state = study_state(server, sid, revision)
    try:
        path = Path(state["pilot"]["figure"]).resolve(strict=True)
        if not path.is_relative_to(service._root(server.out, sid)):
            raise ValueError("Invalid figure")
        return reply(200, path.read_bytes(), "image/png")
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(404, "研究记录或产物不存在")


@router.get(
    "/api/deep/{sid}/experiment/{step}/{name}",
    response_class=Response,
    responses=file_responses(
        "application/json",
        "application/zip",
        "text/csv",
        "application/pdf",
        "image/png",
        "image/svg+xml",
        "text/plain",
    ),
)
def experiment_artifact(server: Workspace, sid: str, step: str, name: str, revision: str | None = None):
    if not re.fullmatch(r"step-\d{2,3}", step) or not re.fullmatch(
        r"method-spec\.json|code-submission\.json|review-findings\.json|run-spec\.json|project\.zip|task-result\.json|comparison\.pdf|comparison\.png|comparison\.svg|predictions\.csv|observations\.csv|metrics\.csv|predict\.py|observation\.json|protocol\.json|verification\.json",
        name,
    ):
        raise HTTPException(404)
    state = study_state(server, sid, revision)
    try:
        if not any(
            a.get("folder") == step and a.get("status") == "observed"
            for a in state.get("harness", {}).get("actions", [])
        ):
            raise ValueError("Unknown experiment step")
        base = Path(state["report"]).parent / "experiment" / step
        path = (base / "runtime" / name if name == "verification.json" else base / name).resolve(
            strict=True
        )
        if not path.is_relative_to(base.resolve()):
            raise ValueError("Invalid experiment artifact")
        kinds = {
            ".zip": "application/zip",
            ".pdf": "application/pdf",
            ".png": "image/png",
            ".svg": "image/svg+xml",
            ".csv": "text/csv; charset=utf-8",
            ".py": "text/plain; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }
        return reply(200, path.read_bytes(), kinds[path.suffix])

    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(404, "研究记录或产物不存在")


@router.post("/api/deep/jobs", status_code=202)
def submit_deep_study(server: Workspace, payload: models.StudySubmission):
    value = payload.model_dump(exclude_unset=True)

    s = server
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
        if "conversation_state" in req:
            raise ValueError("对话状态由绑定会话生成")
        if "pilot_dataset" in req:
            raise ValueError("界面只使用已登记实验数据")
        if (
            req.get("mode") in {"research_and_pilot", "harness"}
            and (s.out / "benchmarks/scifact/qrels.json").exists()
        ):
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
            return reply(429, {"error": "研究队列已满"})
        import time

        s.jobs[jid] = dict(
            id=jid,
            status="queued",
            started=time.monotonic(),
            message="等待研究",
            session_id=sid,
            cancel_requested=False,
        )

    def update(**data):
        with s.lock:
            s.jobs[jid].update(data)

    def work():
        def progress(a):
            update(message=str(a["subquestion"]) + " · " + str(a["expected"]), progress=a)

        try:
            from ..auth.access import active_access
            if active_access.get() is not None:
                active_access.get().credential()
            with s.lock:
                if s.jobs[jid].get("cancel_requested"):
                    s.jobs[jid].update(status="failed", message="已在启动前取消", finished=time.monotonic())
                    return
                s.jobs[jid].update(status="running", message="分解研究问题与资料范围")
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
    return reply(202, dict(id=jid, session_id=sid, status="queued"))
