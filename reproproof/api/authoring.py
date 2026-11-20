"""论文与绘图 FastAPI routes."""

import json
import time
import uuid
from pathlib import Path

from fastapi import APIRouter

from ..web import template_options
from . import models
from .common import Workspace, reply

router = APIRouter(tags=["论文与绘图"])


@router.get("/api/templates")
def templates(server: Workspace):
    from ..template_registry import list_templates

    return reply(200, {"templates": list_templates()})


@router.get("/api/manuscripts")
def manuscripts(server: Workspace):
    from ..manuscript_sources import list_manuscripts

    return reply(200, {"manuscripts": list_manuscripts(server.out)})


@router.get("/api/skills")
def skills(server: Workspace):
    from ..skill_runtime import list_skills

    return reply(200, {"skills": list_skills()})


@router.get("/api/tools")
def tools(server: Workspace):
    from ..authoring_runtime import tools_inventory

    return reply(200, tools_inventory())


@router.get("/api/evidence-runs")
def evidence_runs(server: Workspace):
    patterns = (
        "*/receipt.json",
        "study-*/checks/*/receipt.json",
        "agent-*/experiment/checks/*/receipt.json",
        "agent-*/reproduction-*/experiments/*/receipt.json",
        "reproduction-*/experiments/*/receipt.json",
        "*/study-*/checks/*/receipt.json",
        "*/agent-*/experiment/checks/*/receipt.json",
        "*/reproduction-*/experiments/*/receipt.json",
        "demo-v2-*/studies/study-*/checks/*/receipt.json",
    )
    receipts = set()
    for pattern in patterns:
        receipts.update(server.out.glob(pattern))
    rows = []
    for receipt in sorted(receipts, key=lambda p: p.stat().st_mtime, reverse=True)[:40]:
        try:
            if not receipt.resolve().is_relative_to(server.out) or any(
                part.startswith("clean-validation-") or part == "verified_examples"
                for part in receipt.relative_to(server.out).parts
            ):
                continue
            manifest_path = receipt.with_name("manifest.json")
            if not manifest_path.is_file():
                continue
            data = json.loads(receipt.read_text(encoding="utf-8"))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            protocol = json.loads(receipt.with_name("protocol.json").read_text(encoding="utf-8"))
            if (
                not all(isinstance(v, dict) for v in (data, manifest, protocol))
                or data.get("run_id") != receipt.parent.name
                or manifest.get("format") != 1
            ):
                continue
            if manifest.get("recipe_id"):
                if (
                    manifest.get("recipe_id") != data.get("recipe_id")
                    or manifest.get("recipe_id") != protocol.get("recipe_id")
                    or not isinstance(manifest.get("files"), dict)
                ):
                    continue
            elif manifest.get("run_id") != data.get("run_id") or not isinstance(
                manifest.get("sha256"), dict
            ):
                continue
            rows.append(
                {
                    "path": str(receipt.parent),
                    "title": protocol.get("title")
                    or protocol.get("scope")
                    or protocol.get("id")
                    or receipt.parent.name,
                    "status": data.get("status"),
                    "note": "写作前将重新独立核验",
                }
            )
        except (OSError, ValueError):
            continue
    return reply(200, {"runs": rows})


@router.get("/api/ideas")
def ideas(server: Workspace, q: str = ""):
    return reply(200, {"ideas": server.ideas.list(query=q)})


@router.get("/api/ideas/{idea_id}")
def get_idea(server: Workspace, idea_id: str):
    try:
        idea = server.ideas.get(idea_id)
        return reply(200 if idea else 404, idea or {"error": "idea不存在。"})
    except ValueError as exc:
        return reply(400, {"error": str(exc)})


@router.post("/api/ideas/create", status_code=201)
def create_idea(server: Workspace, payload: models.CreateIdea):
    value = payload.model_dump(exclude_unset=True)
    return reply(201, server.ideas.create(value))


@router.post("/api/ideas/update")
def update_idea(server: Workspace, payload: models.UpdateIdea):
    value = payload.model_dump(exclude_unset=True)
    if "idea_id" not in value:
        raise ValueError("需要idea_id。")
    return reply(
        200, server.ideas.update(value["idea_id"], {k: v for k, v in value.items() if k != "idea_id"})
    )


@router.post("/api/formatting/jobs", status_code=202)
def format_manuscript(server: Workspace, payload: models.FormatPaper):
    value = payload.model_dump(exclude_unset=True)
    template_options(value)
    if (
        set(value)
        - {"request", "source_run", "provider", "chat_id", "template_id", "template_stage", "submission_id"}
        or not isinstance(value.get("request"), str)
        or not 1 <= len(value["request"].strip()) <= 1600
    ):
        raise ValueError("请填写排版要求并选择已登记文稿。")
    source = server.resolve_manuscript_id(value.get("source_run"))
    provider = value.get("provider", "auto")
    if provider not in {"auto", "offline", "local", "deepseek"}:
        raise ValueError("排版模型无效。")
    private = bool(source.get("private_input", True))
    if private and provider == "deepseek":
        raise ValueError("此文稿未授权远程模型，请使用本地或离线模式。")
    if private and provider == "auto":
        provider = "offline"
    chat_id = value.get("chat_id")
    if chat_id and not server.chat_store.get(chat_id):
        raise ValueError("会话不存在。")
    with server.lock:
        if any(j["status"] in {"queued", "running"} for j in server.jobs.values()):
            return reply(409, {"error": "请等待当前任务完成后再调整排版。"})
        chat_id = (
            chat_id or server.chat_store.create("论文排版 · " + source["manuscript"]["title"][:45])["id"]
        )
        if private or provider == "local":
            server.mark_private_chat(chat_id)
        job_id = uuid.uuid4().hex
        server.chat_store.append(chat_id, "user", value["request"])
        message = server.chat_store.append(chat_id, "assistant", "", job_id=job_id, status="pending")
        server.jobs[job_id] = {
            "id": job_id,
            "chat_id": chat_id,
            "status": "queued",
            "message": "等待读取排版技能…",
            "started": time.monotonic(),
        }
    arguments = {
        "request": value["request"],
        "source_run": source["run_dir"],
        "provider": provider,
        "formatting_job": True,
        "chat_id": chat_id,
        "assistant_message_id": message["id"],
        **template_options(value),
    }
    server.executor.submit(server.execute_job, job_id, arguments)
    return reply(202, {"id": job_id, "status": "queued", "chat_id": chat_id})


@router.post("/api/writing/jobs", status_code=202)
def write_manuscript(server: Workspace, payload: models.WritePaper):
    value = payload.model_dump(exclude_unset=True)
    template_options(value)
    if set(value) - {
        "idea_id",
        "provider",
        "formats",
        "diagram_engine",
        "chat_id",
        "request",
        "template_id",
        "template_stage",
        "submission_id",
    } or not value.get("idea_id"):
        raise ValueError("写作参数无效。")
    if not isinstance(value.get("request", ""), str) or len(value.get("request", "")) > 1600:
        raise ValueError("排版要求过长。")
    idea = server.ideas.get(value["idea_id"])
    if not idea:
        raise ValueError("idea不存在。")
    provider = value.get("provider", "auto")
    formats = value.get("formats", ["latex", "docx"])
    engine = value.get("diagram_engine", "svg")
    if (
        provider not in {"auto", "offline", "deepseek", "local"}
        or not isinstance(formats, list)
        or not formats
        or set(formats) - {"latex", "docx"}
        or engine not in {"svg", "visio", "none"}
    ):
        raise ValueError("写作模型、格式或绘图工具无效。")
    if provider == "deepseek" and not idea["allow_remote"]:
        raise ValueError("此idea尚未授权远程模型。")
    with server.lock:
        if any(j["status"] in {"queued", "running"} for j in server.jobs.values()):
            return reply(409, {"error": "请等待当前研究完成后再开始写作。"})
        chat_id = value.get("chat_id") or server.chat_store.create(idea["title"][:60])["id"]
        if not server.chat_store.get(chat_id):
            raise ValueError("会话不存在。")
        if not idea["allow_remote"] or provider == "local":
            server.mark_private_chat(chat_id)
        job_id = uuid.uuid4().hex
        server.chat_store.append(chat_id, "user", "根据idea撰写论文：" + idea["title"])
        message = server.chat_store.append(chat_id, "assistant", "", job_id=job_id, status="pending")
        server.jobs[job_id] = {
            "id": job_id,
            "chat_id": chat_id,
            "status": "queued",
            "message": "等待写作…",
            "started": time.monotonic(),
        }
    arguments = {**value, "writing_job": True, "chat_id": chat_id, "assistant_message_id": message["id"]}
    server.executor.submit(server.execute_job, job_id, arguments)
    return reply(202, {"id": job_id, "status": "queued", "chat_id": chat_id})


@router.post("/api/figures/plot")
def create_plot_request(server: Workspace, payload: models.FigureSpec):
    value = payload.model_dump(exclude_unset=True)
    from ..figures import create_plot

    if set(value) - {"spec", "engine"} or not isinstance(value.get("spec"), dict):
        raise ValueError("需要声明式图形spec。")
    if value["spec"].get("kind") in {"statistical", "method"} or "panels" in value["spec"]:
        from ..paper_figures.web_api import submit_figure

        return submit_figure(server, {"spec": value["spec"]})
    if "csv_path" in value["spec"] and not Path(value["spec"]["csv_path"]).resolve().is_relative_to(
        server.out
    ):
        raise ValueError("网页绘图只读取当前工作区已保存的CSV。")
    result = create_plot(value["spec"], server.out / "figures")
    return reply(200, result)


@router.post("/api/figures/diagram")
def create_diagram_request(server: Workspace, payload: models.FigureSpec):
    value = payload.model_dump(exclude_unset=True)
    from ..figures import create_diagram

    if set(value) - {"spec", "engine"} or not isinstance(value.get("spec"), dict):
        raise ValueError("需要声明式图形spec。")
    if "csv_path" in value["spec"] and not Path(value["spec"]["csv_path"]).resolve().is_relative_to(
        server.out
    ):
        raise ValueError("网页绘图只读取当前工作区已保存的CSV。")
    result = create_diagram(value["spec"], server.out / "figures", value.get("engine", "svg"))
    return reply(200, result)


@router.post("/api/figures/jobs", status_code=202)
def submit_figure_job(server: Workspace, payload: models.FigureJob):
    value = payload.model_dump(exclude_unset=True)
    from ..paper_figures.web_api import submit_figure

    return submit_figure(server, value)


@router.post("/api/figures/cancel")
def cancel_figure_job(server: Workspace, payload: models.CancelJob):
    value = payload.model_dump(exclude_unset=True)
    from ..paper_figures.web_api import cancel_figure

    return cancel_figure(server, value)
