"""工作台与工具 FastAPI routes."""

import html
import json
import os
import subprocess
import uuid

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from ..web import STATIC_DIR, artifact_body_html, artifact_path
from . import models
from .common import Workspace, file_responses, reply

router = APIRouter(tags=["工作台与工具"])


@router.get('/login', response_class=HTMLResponse, include_in_schema=False)
def login_page():
    page = (STATIC_DIR / 'login.html').read_text(encoding='utf-8')
    if os.getenv('REPROPROOF_NO_LOCAL_MODELS') == '1':
        page = page.replace('data-default-login="phone"', 'data-default-login="key"')
    return reply(200, page, 'text/html; charset=utf-8')


@router.get('/static/login.js', include_in_schema=False)
def login_js():
    return reply(200, (STATIC_DIR / 'login.js').read_bytes(), 'application/javascript; charset=utf-8')


@router.get('/static/session.js', include_in_schema=False)
def session_js():
    return reply(200, (STATIC_DIR / 'session.js').read_bytes(), 'application/javascript; charset=utf-8')


@router.get('/static/login.css', include_in_schema=False)
def login_css():
    return reply(200, (STATIC_DIR / 'login.css').read_bytes(), 'text/css; charset=utf-8')


@router.get('/api/models')
def current_models(request: Request):
    access = request.state.access
    model = access.workbench_model
    prefix = {'local': '平台 Qwen · ', 'deepseek': 'DeepSeek · ', 'offline': ''}
    return {'models': [{**model, 'name': prefix[model['provider']] + model['id']}],
            'defaultModel': model['id'], 'loginType': access.login_type}


@router.get("/", response_class=HTMLResponse)
def home():
    return reply(200, (STATIC_DIR / "index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8")


@router.get("/research-capabilities", response_class=HTMLResponse)
def capability_page():
    return reply(
        200, (STATIC_DIR / "capabilities.html").read_text(encoding="utf8"), "text/html; charset=utf-8"
    )


@router.get("/static/app.js", include_in_schema=False)
def app_js():
    return reply(200, (STATIC_DIR / "app.js").read_bytes(), "application/javascript; charset=utf-8")


@router.get("/static/chat_projects.js", include_in_schema=False)
def chat_projects_js():
    return reply(200, (STATIC_DIR / "chat_projects.js").read_bytes(), "application/javascript; charset=utf-8")


@router.get("/static/library_folders.js", include_in_schema=False)
def library_folders_js():
    return reply(200, (STATIC_DIR / "library_folders.js").read_bytes(), "application/javascript; charset=utf-8")


@router.get("/static/app.css", include_in_schema=False)
def app_css():
    return reply(200, (STATIC_DIR / "app.css").read_bytes(), "text/css; charset=utf-8")


@router.get("/static/paired_form.js", include_in_schema=False)
def paired_form_js():
    return reply(200, (STATIC_DIR / "paired_form.js").read_bytes(), "application/javascript; charset=utf-8")


@router.get("/api/catalog")
def catalog(server: Workspace):
    from ..jev import available as jev_available
    from ..papers import PROVIDERS

    from ..auth.access import active_access, remote_available
    access = active_access.get()
    return reply(
        200,
        {
            "sources": [{"path": p} for p in server.sources],
            "cases": [{"path": p} for p in server.cases],
            "resource_search": {
                "academic_providers": list(PROVIDERS),
                "web_search_configured": bool(os.getenv("BRAVE_SEARCH_API_KEY", "").strip()),
                "openalex_key_configured": bool(os.getenv("OPENALEX_API_KEY", "").strip()),
                "unpaywall_configured": bool(os.getenv("UNPAYWALL_EMAIL", "").strip()),
                "institutional_access": "manual_handoff",
            },
            "local_models_disabled": os.getenv("REPROPROOF_NO_LOCAL_MODELS") == "1",
            "jev_available": False if access else jev_available(),
            "deepseek_available": remote_available(),
            "session_model": access.workbench_model if access else None,
        },
    )


@router.get("/api/research-capabilities")
def capabilities(server: Workspace):
    from ..harness.manage import manage

    return reply(200, manage(server.out, {}))


@router.get("/api/mcp")
def mcp(server: Workspace):
    from ..mcp_client import MCPHub, load_config

    try:
        hub = MCPHub(server.mcp_config, server.root)
        config = load_config(server.mcp_config, server.root)
        from ..auth.access import active_access
        if active_access.get() is not None and not active_access.get().admin:
            config = {'servers': []}  # Never return tool secrets to ordinary accounts.
        return reply(200, {**hub.describe(), "configured": bool(config["servers"]), "config": config})
    except ValueError as exc:
        return reply(400, {"error": str(exc)})


@router.get(
    "/artifacts/{name:path}",
    response_class=Response,
    responses=file_responses(
        "text/html",
        "application/pdf",
        "application/json",
        "application/zip",
        "image/png",
        "text/csv",
        "application/octet-stream",
    ),
)
def artifact(server: Workspace, name: str, download: str | None = None):
    try:
        path = artifact_path(server.out, name)
        if path.stat().st_size > (12 if path.suffix == ".pdf" else 4) * 1024 * 1024:
            raise ValueError("证据超过网页展示上限，请使用本地文件查看。")
        kinds = {
            ".png": "image/png",
            ".svg": "image/svg+xml",
            ".pdf": "application/pdf",
            ".html": "text/html; charset=utf-8",
            ".bib": "application/x-bibtex; charset=utf-8",
            ".csv": "text/csv; charset=utf-8",
            ".drawio": "application/xml; charset=utf-8",
            ".py": "text/plain; charset=utf-8",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".tex": "application/x-tex; charset=utf-8",
            ".vsdx": "application/vnd.ms-visio.drawing",
            ".zip": "application/zip",
        }
        if path.suffix in kinds:
            return reply(200, path.read_bytes(), kinds[path.suffix])
        if download == "1":
            return reply(
                200,
                path.read_bytes(),
                "application/json; charset=utf-8"
                if path.suffix == ".json"
                else "text/plain; charset=utf-8",
            )
        body = path.read_text(encoding="utf-8-sig")
        escaped = artifact_body_html(body, path, server.out) if path.suffix == ".md" else html.escape(body)
        title = html.escape(path.name)
        page = f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{title}</title><style>body{{font:15px/1.7 system-ui;margin:24px;color:#20323d}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}}</style><h1>{title}</h1><pre>{escaped}</pre></html>'
        return reply(200, page, "text/html; charset=utf-8")
    except (ValueError, OSError):
        return reply(404, {"error": "证据不可读取。"})


@router.post("/api/research-capabilities")
def manage_capability(server: Workspace, value: dict):
    from ..harness.manage import manage

    try:
        if isinstance(value, dict) and value.get("op") == "pause":
            with server.lock:
                for job in server.jobs.values():
                    if job.get("session_id") == value.get("session") and job.get("status") == "queued":
                        job.update(cancel_requested=True, message="等待取消")
                        return reply(200, {"status": "cancel_requested"})
        return reply(200, manage(server.out, value))
    except (ValueError, OSError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
        return reply(400, {"error": str(exc)[:300]})


@router.post("/api/mcp/config")
def configure_mcp(server: Workspace, payload: models.MCPConfig):
    value = payload.model_dump(exclude_unset=True)
    from ..mcp_client import MCPHub, write_config

    path, root = server.mcp_config, server.root
    if set(value) != {"config"}:
        raise ValueError("需要完整MCP配置。")
    with server.lock:
        config = write_config(path, value["config"], root)
    return reply(200, {"config": config, **MCPHub(path, root).describe()})


@router.post("/api/mcp/demo")
def demo_mcp(server: Workspace, value: dict):
    from ..mcp_client import MCPHub, load_config, write_config

    path, root = server.mcp_config, server.root
    if value:
        raise ValueError("示范服务器不接受额外参数。")
    with server.lock:
        config = load_config(path, root)
        config["servers"].setdefault(
            "research-demo",
            {
                "transport": "stdio",
                "command": "{python}",
                "args": ["-m", "reproproof.mcp_demo_server"],
                "cwd": "{root}",
                "env": {},
                "enabled": True,
                "allowed_tools": ["mean", "echo"],
                "auto_tools": ["mean"],
                "timeout_seconds": 20,
            },
        )
        config = write_config(path, config, root)
    return reply(200, {"config": config, **MCPHub(path, root).describe()})


@router.post("/api/mcp/inspect")
async def mcp_inspect(server: Workspace, payload: models.MCPServer):
    value = payload.model_dump(exclude_unset=True)
    from ..mcp_client import MCPHub

    path, root = server.mcp_config, server.root
    hub = MCPHub(path, root)
    result = await hub.inspect(value["server"])
    return result


@router.post("/api/mcp/call")
async def mcp_call(server: Workspace, payload: models.MCPCall):
    value = payload.model_dump(exclude_unset=True)
    from ..mcp_client import MCPHub

    path, root = server.mcp_config, server.root
    hub = MCPHub(path, root)
    result = await hub.call_tool(value["server"], value["tool"], value["arguments"], automatic=False)
    folder = server.out / ("mcp-manual-" + uuid.uuid4().hex)
    folder.mkdir()
    (folder / "mcp-results.json").write_text(
        json.dumps(
            {
                "server": value["server"],
                "tool": value["tool"],
                "arguments": value["arguments"],
                "result": result,
                "verification_recomputed": False,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return result


@router.post("/api/mcp/resource")
async def mcp_resource(server: Workspace, payload: models.MCPResource):
    value = payload.model_dump(exclude_unset=True)
    from ..mcp_client import MCPHub

    path, root = server.mcp_config, server.root
    hub = MCPHub(path, root)
    result = await hub.read_resource(value["server"], value["uri"])
    return result


@router.post("/api/mcp/prompt")
async def mcp_prompt(server: Workspace, payload: models.MCPPrompt):
    value = payload.model_dump(exclude_unset=True)
    from ..mcp_client import MCPHub

    path, root = server.mcp_config, server.root
    hub = MCPHub(path, root)
    result = await hub.get_prompt(value["server"], value["name"], value.get("arguments"))
    return result
