"""Account router and error contract installed on the workbench ASGI application."""
import threading
from fastapi.responses import JSONResponse
from pymysql.err import DatabaseError
from .router import router
from .service import AuthError


def install_auth(app, settings=None, database=None, *, required=True, key_verifier=None, identity_secret=None):
    app.state.auth = None
    app.state.auth_settings = settings
    app.state.auth_database = database
    app.state.auth_lock = threading.Lock()
    from types import SimpleNamespace
    from .router import service
    from .sessions import Sessions
    from .http import SessionPolicy
    app.state.sessions = Sessions(lambda: service(SimpleNamespace(app=app)), verifier=key_verifier, identity_secret=identity_secret)
    app.add_middleware(SessionPolicy, sessions=app.state.sessions, required=required)
    app.include_router(router)

    @app.exception_handler(AuthError)
    async def auth_error(request, error):
        headers = {'WWW-Authenticate': 'Bearer'} if error.status == 401 else {}
        return JSONResponse({'code': error.code, 'message': error.message}, status_code=error.status, headers=headers)

    @app.exception_handler(DatabaseError)
    async def database_error(request, error):
        if error.args[0] == 1146:
            return JSONResponse({'code': 'SCHEMA_NOT_INITIALIZED', 'message': '请管理员执行 scripts/init_application_mysql.sql 初始化应用表'}, status_code=503)
        return JSONResponse({'code': 'DATABASE_UNAVAILABLE', 'message': '账号或会话数据库暂时不可用'}, status_code=503)


def validation_response(error):
    errors = error.errors()
    if any(item['type'] == 'json_invalid' for item in errors):
        return JSONResponse({'code': 'INVALID_JSON', 'message': '请求JSON格式无效'}, status_code=400)
    field = str(errors[0]['loc'][-1])
    return JSONResponse({'code': 'VALIDATION_FAILED', 'message': field + ' 请求参数无效'}, status_code=400)
