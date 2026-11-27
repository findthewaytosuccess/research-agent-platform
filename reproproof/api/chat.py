"""会话与任务 FastAPI routes."""

import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from ..web import template_options
from . import models
from .common import Workspace, reply

router = APIRouter(tags=["会话与任务"])


@router.get("/api/chats")
def chats(server: Workspace, project_id: str | None = None, trash: bool = False):
    return reply(200, {"chats": server.chat_store.list(project_id=project_id, trash=trash)})


@router.get("/api/uploads")
def uploads(server: Workspace, chat_id: str = ""):
    try:
        if not server.chat_store.get(chat_id):
            raise ValueError()
        return reply(200, {"uploads": server.uploads.list(chat_id)})
    except ValueError:
        return reply(400, {"error": "会话不存在。"})


@router.get("/api/chats/{chat_id}")
def chat(server: Workspace, chat_id: str):
    try:
        from ..analyst.literature_view import present_history

        chat = server.chat_store.get(chat_id)
        if chat:
            present_history(server, chat)
        for message in (chat or {}).get("messages", []):
            if message.get("role") == "assistant" and message.get("result"):
                manuscript = server.manuscript_for_message(message)
                if manuscript:
                    message["result"]["manuscript_run"] = (
                        Path(manuscript["run_dir"]).relative_to(server.out).as_posix()
                    )
        return reply(200 if chat else 404, chat or {"error": "会话不存在。"})
    except ValueError:
        return reply(400, {"error": "会话ID无效。"})


@router.get("/api/jobs/{job_id}")
def job(server: Workspace, job_id: str):
    job = server.job_snapshot(job_id)
    return reply(200 if job else 404, job or {"error": "任务不存在。"})


def require_chat(server, chat_id):
    if not re.fullmatch("[a-f0-9]{32}", chat_id) or not server.chat_store.get(chat_id):
        raise HTTPException(404)


@router.get("/api/conversations/{chat_id}/state")
def state(server: Workspace, chat_id: str):
    require_chat(server, chat_id)
    return server.conversation.state(chat_id)


@router.get("/api/conversations/{chat_id}/project-memory")
def project_memory(server: Workspace, chat_id: str, q: str = "", ref: str | None = None):
    from ..project_memory import view
    require_chat(server, chat_id)
    if len(q) > 500 or (ref is not None and not re.fullmatch(r"[a-f0-9]{32}",ref)):
        raise ValueError("项目记忆查询格式无效。")
    with server.conversation.mem.db() as db:
        db.execute("BEGIN")
        return view(db, chat_id, query=q, read=ref)


@router.get("/api/conversations/{chat_id}/trace")
def trace(server: Workspace, chat_id: str, run: str | None = None):
    require_chat(server, chat_id)
    return {"events": server.conversation.mem.events(chat_id, owner=run)}


@router.get("/api/conversations/{chat_id}/recall")
def recall(
    server: Workspace,
    chat_id: str,
    q: str = "",
    mid: str | None = None,
    since: str | None = None,
    until: str | None = None,
    task: str | None = None,
):
    require_chat(server, chat_id)
    return {
        "matches": server.conversation.mem.recall(chat_id, q, mid=mid, since=since, until=until, task=task)
    }


@router.post("/api/conversation-study", status_code=202)
def submit_study_turn(server: Workspace, payload: models.ConversationStudy):
    value = payload.model_dump(exclude_unset=True)
    from ..conversation_binding import submit

    return reply(202, submit(server.conversation, value))


@router.post("/api/chats", status_code=201)
def create_chat(server: Workspace, payload: models.ChatCreate):
    with server.library.folders.destination(payload.project_id):
        return reply(201, server.chat_store.create(payload.title, project_id=payload.project_id))


@router.post("/api/chats/{chat_id}/rename")
def rename_chat(server: Workspace, chat_id: str, payload: models.ChatRename):
    chat = server.chat_store.rename(chat_id, payload.title)
    return {"id": chat["id"], "title": chat["title"]}


@router.post("/api/chats/{chat_id}/move")
def move_chat(server: Workspace, chat_id: str, payload: models.ChatMove):
    with server.library.folders.destination(payload.project_id):
        return server.chat_store.move(chat_id, payload.project_id)


@router.post("/api/chats/{chat_id}/trash")
def trash_chat(server: Workspace, chat_id: str):
    from ..chat_store import ChatBusyError
    try:
        return server.chat_store.set_trashed(chat_id, True)
    except ChatBusyError as exc:
        return reply(409, {"error": str(exc)})


@router.post("/api/chats/{chat_id}/restore")
def restore_chat(server: Workspace, chat_id: str):
    return server.chat_store.set_trashed(chat_id, False)


@router.post("/api/uploads", status_code=201)
def upload(server: Workspace, payload: models.Upload):
    value = payload.model_dump(exclude_unset=True)
    if not server.chat_store.get(value["chat_id"]):
        raise ValueError("请在当前会话中上传附件。")
    record = server.uploads.put(value["chat_id"], value["name"], value["content"])
    return reply(201, record)


def prepare_request(server, payload):
    """Resolve registered references and privacy before dispatching any model call."""
    value = payload.model_dump(exclude_unset=True)
    if value.get("folder_id"):
        value["collection"] = server.library.folders.get(value["folder_id"])["path"]
    for key in ("sources", "cases"):
        names = value[key]
        catalog = getattr(server, key)
        if any(n not in catalog for n in names):
            raise ValueError("请从页面提供的资料和协议中选择。")
        value[key] = [catalog[n] for n in dict.fromkeys(names)]
    selected_idea = None
    if value.get("idea_id"):
        selected_idea = server.ideas.get(value["idea_id"])
        if not selected_idea:
            raise ValueError("idea不存在。")
        if not selected_idea["allow_remote"] and value.get("provider") == "deepseek":
            raise ValueError("此idea尚未授权远程模型。")
    refs = value.get("paper_refs", [])
    if any(not 1 <= len(ref) <= 1000 for ref in refs):
        raise ValueError("论文标识无效。")
    # Browser requests use public identifiers or records already in this local library.

    if any(
        not (
            r.startswith(("arxiv:", "doi:", "library:", "https://arxiv.org/", "https://doi.org/"))
            or re.fullmatch(r"(?:\d{4}\.\d{4,5}(?:v\d+)?|10\.\d{4,9}/[-A-Za-z0-9._;()/:+]+)", r)
        )
        for r in refs
    ):
        raise ValueError("网页请使用公开论文标识或已入库记录；本地路径由CLI显式提供。")
    from ..paper_input import extract_references

    library_refs = [
        r
        for r in dict.fromkeys([*refs, *extract_references(value["question"])])
        if r.startswith("library:")
    ]
    library_private = False
    for ref in library_refs:
        rec = server.library.get(ref[8:])
        if not rec:
            raise ValueError("所选文库条目不存在。")
        library_private = library_private or not rec.get("public", False)
    if library_private:
        if value.get("provider") == "deepseek":
            raise ValueError("私有文库条目请选择本地或离线模式。")
        if value.get("provider", "auto") == "auto":
            value["provider"] = "offline"
        value.update(network=False, intent_provider="offline", mcp_servers=[], embedding="lexical")
    if (
        type(value.get("reproduction_execute", True)) is not bool
        or not isinstance(value.get("collection", "默认文库"), str)
        or not 1 <= len(value.get("collection", "默认文库")) <= 120
    ):
        raise ValueError("复现或文库选项无效。")
    mcp_servers = value.get("mcp_servers", [])
    if (
        not isinstance(mcp_servers, list)
        or len(mcp_servers) > 4
        or any(not isinstance(n, str) for n in mcp_servers)
    ):
        raise ValueError("MCP服务器选择无效。")
    if mcp_servers:
        from ..mcp_client import MCPHub

        known = {
            s["name"] for s in MCPHub(server.mcp_config, server.root).describe()["servers"] if s["enabled"]
        }
        if any(n not in known for n in mcp_servers):
            raise ValueError("请选择已配置且启用的MCP服务器。")
    chat_id = value.get("chat_id")
    if chat_id and not server.chat_store.exists(chat_id):
        raise ValueError("会话不存在。")
    uploads = server.uploads.resolve(chat_id, value.get("upload_ids", []))
    if len(value["sources"]) + len(uploads) > 12:
        raise ValueError("每轮最多选择 12 份材料。")
    if uploads:
        if value.get("mode") != "agent" or not chat_id:
            raise ValueError("上传资料需使用本会话的智能体模式。")
        if value.get("provider") == "deepseek":
            raise ValueError("私有附件请选择本地、离线或自动模式。")
        if value.get("provider", "auto") == "auto":
            value["provider"] = "offline"
        value.update(network=False, intent_provider="offline", mcp_servers=[], embedding="lexical")
        value["sources"] += uploads
    selected_manuscript = None
    template_options(value)
    if value.get("manuscript_run"):
        if value.get("mode") != "agent":
            raise ValueError("论文排版需要智能体模式。")
        selected_manuscript = server.resolve_manuscript_id(value["manuscript_run"])
    elif value.get("mode") == "agent" and re.search(
        r"模板|排版|三线表|字体|字号|宋体|标题|表格|行距|页边距|版式|白底|居中|typograph|reformat|font|format.{0,12}(?:paper|manuscript)",
        value["question"],
        re.I,
    ):
        selected_manuscript = server.latest_chat_manuscript(chat_id)
    if selected_manuscript:
        value["manuscript_run"] = selected_manuscript["run_dir"]
        if selected_manuscript.get("private_input", True):
            if value.get("provider") == "deepseek":
                raise ValueError("此文稿未授权远程模型，请选择本地或离线模式。")
            if value.get("provider") == "auto":
                value["provider"] = "offline"
            value.update(network=False, intent_provider="offline", mcp_servers=[])
    if value.get("plot_request") is not None:
        if not isinstance(value["plot_request"], dict) or not chat_id:
            raise ValueError("请在本会话提交绘图规格。")
        from ..paper_figures.web_api import scoped_request

        value["plot_request"] = scoped_request(
            server, value["plot_request"], chat_id, value.get("upload_ids", [])
        )
    private = (
        library_private
        or uploads
        or value.get("provider") == "local"
        or selected_idea
        and not selected_idea["allow_remote"]
        or selected_manuscript
        and selected_manuscript.get("private_input", True)
    )
    return value, bool(private)


@router.post(
    "/api/turns",
    responses={
        200: {
            "description": "JSON 回执，或按 Accept 请求返回 NDJSON 实时事件流。",
            "content": {"application/x-ndjson": {"schema": {"type": "string"}}},
        }
    },
)
def submit_turn(request: Request, server: Workspace, payload: models.TurnRequest):
    from .stream import stream_turn

    value, private = prepare_request(server, payload)
    chat_id = value["chat_id"]
    if value.get("dataset"):
        from ..harness.catalog import Catalog

        meta = Catalog(server.out).datasets().get(value["dataset"])
        if not meta:
            raise ValueError("未登记此实验表")
        private = private or not meta["public"]
    if private:
        server.mark_private_chat(chat_id)
    if "application/x-ndjson" in request.headers.get("Accept", ""):
        return stream_turn(server, value)
    result = server.conversation.turn(value)
    return reply(200, result)


@router.post("/api/jobs", status_code=202, response_model=models.JobReceipt)
def submit_job(server: Workspace, payload: models.JobRequest):
    value, private = prepare_request(server, payload)
    chat_id = value.get("chat_id")
    with server.lock:
        active = sum(j["status"] in {"queued", "running"} for j in server.jobs.values())
        if active >= 2 or len(server.jobs) >= 100:
            return reply(429, {"error": "已有研究正在执行，或本次服务已达到 100 个任务上限。"})
        if chat_id and any(
            j.get("chat_id") == chat_id and j["status"] in {"queued", "running"}
            for j in server.jobs.values()
        ):
            return reply(409, {"error": "该会话仍有研究正在运行。"})
        if not chat_id:
            project_id = value.get("chat_project_id")
            with server.library.folders.destination(project_id):
                chat_id = server.chat_store.create(value["question"][:60], project_id=project_id)["id"]
        conversation = server.chat_store.history_to_context(chat_id)
        # Local-model history is not silently transmitted if a later turn switches remote.
        old = server.chat_store.get(chat_id)
        private_history = server.chat_is_private(chat_id) or any(
            m.get("result", {}).get("provider") == "local" or m.get("result", {}).get("private_input")
            for m in old["messages"]
        )
        external_context = (
            value.get("provider") in {"deepseek", "auto"}
            or value.get("intent_provider") in {"jev", "auto"}
            or value.get("network", True)
            or bool(value.get("mcp_servers"))
        )
        if external_context and private_history:
            conversation = []
        if private:
            server.mark_private_chat(chat_id)
        job_id = uuid.uuid4().hex
        if not old["messages"] and old["title"] == "新研究":
            server.chat_store.rename(chat_id, value["question"][:60])
        server.chat_store.append(chat_id, "user", value["question"])
        pending = server.chat_store.append(chat_id, "assistant", "", job_id=job_id, status="pending")
        value.update(chat_id=chat_id, assistant_message_id=pending["id"], conversation=conversation)
        server.jobs[job_id] = {
            "id": job_id,
            "status": "queued",
            "chat_id": chat_id,
            "message": "等待开始研究。",
            "started": time.monotonic(),
        }
    server.executor.submit(server.execute_job, job_id, value)
    return reply(202, {"id": job_id, "status": "queued", "chat_id": chat_id})
