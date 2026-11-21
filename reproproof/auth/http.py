"""One authentication boundary for API, HTML pages, downloads and model access."""
from http.cookies import SimpleCookie, CookieError
import re
import threading
import time

from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from pymysql.err import DatabaseError

from .access import bound
from .security import token_hash
from .service import AuthError

COOKIE = 'reproproof_session'
PUBLIC_AUTH = {'/api/auth/register', '/api/auth/login', '/api/auth/api-key/login'}
ADMIN_WRITES = {'/api/mcp/config', '/api/mcp/demo', '/api/research-capabilities'}


class SessionPolicy:
    def __init__(self, app, *, sessions, required=True):
        self.app, self.sessions, self.required = app, sessions, required
        self.attempts = {}
        self.lock = threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not self.required:
            return await self.app(scope, receive, send)
        path, method = scope['path'], scope['method']
        public = path == '/login' or path.startswith('/static/') or path in PUBLIC_AUTH
        if public:
            if path in PUBLIC_AUTH and method == 'POST':
                client = (scope.get('client') or ('unknown', 0))[0]
                clock = time.monotonic()
                with self.lock:
                    self.attempts = {k: v for k, v in self.attempts.items() if v[1] > clock}
                    count, until = self.attempts.get(client, (0, clock + 60))
                    self.attempts[client] = count + 1, until
                if count >= 20:
                    return await JSONResponse({'code': 'TOO_MANY_ATTEMPTS', 'message': '登录尝试过于频繁，请稍后重试'}, status_code=429)(scope, receive, send)
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        header = headers.get('authorization')
        cookie = SimpleCookie()
        try:
            cookie.load(headers.get('cookie', ''))
        except CookieError:
            pass
        raw = cookie[COOKIE].value if COOKIE in cookie else None
        if header is not None:
            raw = header[7:] if re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}', header, re.I) else None
        try:
            if not raw or not re.fullmatch(r'[A-Za-z0-9_-]{43}', raw):
                raise AuthError(401, 'UNAUTHENTICATED', '请先登录')
            if method in {'POST', 'PUT', 'PATCH', 'DELETE'} and header is None:
                # Cookie authentication needs explicit same-origin CSRF protection.
                from urllib.parse import urlsplit
                import os
                origin = headers.get('origin')
                parsed = urlsplit(origin or '')
                public = urlsplit(os.getenv('REPROPROOF_PUBLIC_ORIGIN', '').rstrip('/'))
                scheme = public.scheme if public.netloc == headers.get('host') else scope.get('scheme', 'http')
                if parsed.netloc != headers.get('host') or parsed.scheme != scheme:
                    raise AuthError(403, 'INVALID_ORIGIN', '请从当前应用页面提交请求')
            access, row = await run_in_threadpool(self.sessions.resolve, token_hash(raw))
            if method != 'GET' and path in ADMIN_WRITES and not access.admin:
                raise AuthError(403, 'ADMIN_REQUIRED', '此操作需要管理员权限')
            scope.setdefault('state', {}).update(access=access, identity=self.sessions.profile(access, row))
            with bound(access):
                return await self.app(scope, receive, send)
        except AuthError as error:
            if error.status == 401 and (path in {'/', '/docs', '/deep-research', '/research-capabilities'}):
                response = RedirectResponse('/login', status_code=303)
            else:
                response = JSONResponse({'code': error.code, 'message': error.message}, status_code=error.status,
                                        headers={'WWW-Authenticate': 'Bearer'} if error.status == 401 else {})
            return await response(scope, receive, send)
        except DatabaseError as error:
            missing = error.args[0] == 1146
            return await JSONResponse({'code': 'SCHEMA_NOT_INITIALIZED' if missing else 'DATABASE_UNAVAILABLE',
                                       'message': '请管理员执行 scripts/init_application_mysql.sql 初始化应用表' if missing else '登录数据库暂时不可用，请联系管理员'}, status_code=503)(scope, receive, send)


def set_cookie(response, token, expires, request):
    import os
    from datetime import datetime, timezone
    secure = request.url.scheme == 'https' or os.getenv('REPROPROOF_PUBLIC_ORIGIN', '').startswith('https://')
    age = max(0, int((expires - datetime.now(timezone.utc)).total_seconds()))
    response.set_cookie(COOKIE, token, max_age=age, httponly=True, secure=secure,
                        samesite='strict', path='/')
