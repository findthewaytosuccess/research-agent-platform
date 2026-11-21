"""Shared HTTP responses and per-application workspace injection."""

from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, Request
from fastapi.responses import JSONResponse, Response

from ..web import Workbench


async def workspace(request: Request) -> Workbench:
    if request.app.state.auth_required:
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(request.app.state.workspaces.get, request.state.access)
    return request.app.state.workbench


Workspace = Annotated[Workbench, Depends(workspace)]


def reply(status, content, media_type="application/json", *, attachment=None):
    headers = {}
    if attachment:
        headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(attachment, safe="")
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if isinstance(content, (dict, list)):
        return JSONResponse(content, status_code=status, headers=headers)
    return Response(content, status_code=status, media_type=media_type, headers=headers)


def file_responses(*media_types):
    """Describe binary and rendered artifacts without a misleading JSON response schema."""
    return {
        200: {
            "description": "文件或页面",
            "content": {t: {"schema": {"type": "string", "format": "binary"}} for t in media_types},
        }
    }
