"""ASGI application factory. Each lifespan owns one workspace and research pool."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi_offline import FastAPIOffline
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException

from ..web import Workbench
from .models import ErrorResponse


class WorkbenchPolicy:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        port = (scope.get("server") or ("localhost", 80))[1] or 80
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        public_origin = os.environ.get('REPROPROOF_PUBLIC_ORIGIN', '').rstrip('/')
        public = urlsplit(public_origin)
        if public.scheme == 'https' and public.netloc and public.path == '' and not public.username and not public.query and not public.fragment:
            allowed_hosts.add(public.netloc)
        expected_origin = public_origin if host == public.netloc else scope.get('scheme', 'http') + '://' + host
        if port == 80:
            allowed_hosts.update({"localhost", "127.0.0.1"})

        async def secured(message):
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                out["Cache-Control"] = "no-store"
                out["X-Content-Type-Options"] = "nosniff"
                out["Referrer-Policy"] = "no-referrer"
                out["Content-Security-Policy"] = (
                    "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'"
                    if path.startswith("/artifacts/")
                    else "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'; connect-src 'self'; img-src 'self' data:"
                )
            await send(message)

        async def reject(code, detail):
            await JSONResponse({"error": detail}, status_code=code)(scope, receive, secured)

        if host not in allowed_hosts:
            return await reject(403, "仅允许本机工作台地址。")
        account = path.startswith('/api/auth/')
        if scope["method"] not in ({'POST', 'PUT', 'PATCH', 'DELETE'} if account else {'POST'}):
            return await self.app(scope, receive, secured)
        if (not account or headers.get('origin') is not None) and headers.get("origin") != expected_origin:
            return await reject(403, "拒绝跨来源提交。请从本机工作台页面操作。")
        if account and path == '/api/auth/logout' and scope['method'] == 'POST' and headers.get('content-length', '0') == '0' and not headers.get('transfer-encoding'):
            return await self.app(scope, receive, secured)
        if headers.get("content-type", "").partition(";")[0].strip() != "application/json":
            return await reject(415, "仅接受 JSON 请求。")
        limit = 16 * 1024 * 1024 + 8192 if path in {"/api/uploads", "/api/library/attach-pdf"} else 131072
        try:
            length = int(headers.get("content-length", "0"))
        except ValueError:
            return await reject(400, "请求读取失败。")
        if not 0 < length <= limit:
            return await reject(413, "请求大小不合法。")
        # Enforce the limit before FastAPI parses JSON, including on the ASGI entry.
        data = bytearray()
        try:
            while True:
                part = await asyncio.wait_for(receive(), timeout=15)
                if part["type"] == "http.disconnect":
                    return
                chunk = part.get("body", b"")
                if len(data) + len(chunk) > length:
                    return await reject(413, "请求大小不合法。")
                data.extend(chunk)
                if not part.get("more_body"):
                    break
        except asyncio.TimeoutError:
            return await reject(400, "请求读取超时。")
        if len(data) != length:
            return await reject(400, "请求读取失败。")
        body = bytes(data)

        async def replay():
            nonlocal body
            if body is not None:
                chunk, body = body, None
                return {"type": "http.request", "body": chunk, "more_body": False}
            return await receive()

        await self.app(scope, replay, secured)


def create_app(root=None, out=None, *, workbench=None, auth_settings=None, auth_database=None,
               auth_required=True, key_verifier=None, identity_secret=None):
    from . import authoring, chat, library, research, workspace_routes

    @asynccontextmanager
    async def lifespan(app):
        from ..auth.access import authenticated_runtime
        from contextlib import nullcontext
        runtime = authenticated_runtime() if auth_required else nullcontext()
        runtime.__enter__()
        if workbench is None and not auth_required:
            app.state.workbench = await run_in_threadpool(
                Workbench,
                root or Path(__file__).resolve().parents[2],
                out or os.environ.get("REPROPROOF_WORKSPACE", "runs"),
            )
        try:
            yield
        finally:
            if auth_required:
                await run_in_threadpool(app.state.workspaces.close)
            elif workbench is None:
                await run_in_threadpool(app.state.workbench.close)
            runtime.__exit__(None, None, None)

    app = FastAPIOffline(
        title="ReproProof 科研工作台",
        version="1.0",
        lifespan=lifespan,
        docs_url="/docs",
        static_url="/docs-assets",
        responses={"4XX": {"model": ErrorResponse, "description": "客户端请求错误，原因见 error 字段。"}},
        redoc_url=None,
        redirect_slashes=False,
    )
    if workbench is not None:
        app.state.workbench = workbench
    for module in (chat, research, library, authoring, workspace_routes):
        app.include_router(module.router)
    from ..auth.integration import install_auth, validation_response
    install_auth(app, auth_settings, auth_database, required=auth_required,
                 key_verifier=key_verifier, identity_secret=identity_secret)
    app.state.auth_required = auth_required
    if auth_required:
        from ..auth.workspaces import Workspaces
        app.state.workspaces = Workspaces(root or Path(__file__).resolve().parents[2],
                                         out or (workbench.out if workbench else os.environ.get('REPROPROOF_WORKSPACE', 'runs')))
    app.add_middleware(WorkbenchPolicy)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        if request.url.path.startswith('/api/auth/'):
            return validation_response(exc)
        return JSONResponse({"error": "请求参数无效；请检查必填项、字段类型和预算。"}, status_code=400)

    @app.exception_handler(ValueError)
    @app.exception_handler(TypeError)
    async def invalid_value(request, exc):
        from ..mysql_chat_store import StorageSetupError
        if isinstance(exc, StorageSetupError):
            return JSONResponse({'code': 'STORAGE_NOT_INITIALIZED', 'message': str(exc)}, status_code=503)
        path = request.url.path
        explicit = (
            path.startswith(("/api/mcp/", "/api/formatting/", "/api/uploads", "/api/library/"))
            or "附件" in str(exc)
            or "文稿" in str(exc)
        )
        return JSONResponse(
            {"error": str(exc) if explicit else "请求参数无效；请检查问题、资料、候选协议和预算。"},
            status_code=400,
        )

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return JSONResponse(
            {
                "error": "页面不存在。"
                if exc.status_code == 404 and exc.detail == "Not Found"
                else str(exc.detail)
            },
            status_code=exc.status_code,
            headers=exc.headers,
        )

    original_openapi = app.openapi
    def authenticated_openapi():
        schema = original_openapi()
        schemes = schema.setdefault('components', {}).setdefault('securitySchemes', {})
        schemes.setdefault('HTTPBearer', {'type': 'http', 'scheme': 'bearer'})
        schemes['ApplicationCookie'] = {'type': 'apiKey', 'in': 'cookie', 'name': 'reproproof_session'}
        schema['security'] = [{'HTTPBearer': []}, {'ApplicationCookie': []}]
        for path in ('/api/auth/register', '/api/auth/login', '/api/auth/api-key/login'):
            if path in schema['paths']:
                schema['paths'][path]['post']['security'] = []
        return schema
    app.openapi = authenticated_openapi
    return app
