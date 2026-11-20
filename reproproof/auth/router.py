import re
from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPBearer
from .models import APIKeyLoginRequest, ChangePasswordRequest, LoginRequest, LoginResponse, RegisterRequest, UserProfile
from .security import token_hash
from .service import AuthError
from .service import AuthService
from .config import Settings
from .database import Database

bearer = HTTPBearer(auto_error=False)


def service(request: Request):
    state = request.app.state
    with state.auth_lock:
        if state.auth is None:
            try:
                settings = state.auth_settings or Settings.from_env()
            except ValueError:
                raise AuthError(503, 'AUTH_NOT_CONFIGURED', '账号服务尚未配置数据库连接') from None
            state.auth = AuthService(state.auth_database or Database(settings), settings.token_ttl)
    return state.auth


def optional_identity(request: Request, credential=Depends(bearer)):
    if getattr(request.state, 'access', None) is not None:
        return request.state.identity, request.state.access.session_hash
    header = request.headers.get('Authorization')
    if header is None:
        return None
    if not re.fullmatch(r'Bearer [A-Za-z0-9_-]{43}', header, re.I):
        raise AuthError(401, 'UNAUTHENTICATED', '请登录或重新登录')
    digest = token_hash(header[7:])
    access, row = request.app.state.sessions.resolve(digest)
    request.state.access = access
    request.state.identity = request.app.state.sessions.profile(access, row)
    return request.state.identity, digest


def current_identity(identity=Depends(optional_identity)):
    if identity is None:
        raise AuthError(401, 'UNAUTHENTICATED', '请登录或重新登录')
    return identity


router = APIRouter(prefix='/api/auth', tags=['账号'], dependencies=[Depends(optional_identity)])


@router.post('/register', status_code=201, response_model=UserProfile)
def register(body: RegisterRequest, request: Request):
    return service(request).register(body)


@router.post('/login', response_model=LoginResponse)
def login(body: LoginRequest, request: Request, response: Response):
    from .http import set_cookie
    value = service(request).login(body)
    access, row = request.app.state.sessions.resolve(token_hash(value['accessToken']))
    value['user'] = request.app.state.sessions.profile(access, row)
    set_cookie(response, value['accessToken'], value['expiresAt'], request)
    return value


@router.post('/api-key/login', response_model=LoginResponse)
def api_key_login(body: APIKeyLoginRequest, request: Request, response: Response):
    from .http import set_cookie
    value = request.app.state.sessions.key_login(body.apiKey, body.model)
    set_cookie(response, value['accessToken'], value['expiresAt'], request)
    return value


@router.get('/me', response_model=UserProfile)
def me(identity=Depends(current_identity)):
    return identity[0]


@router.put('/password', status_code=204)
def change_password(body: ChangePasswordRequest, request: Request, identity=Depends(current_identity)):
    if getattr(request.state, 'access', None) is not None and request.state.access.login_type != 'phone':
        raise AuthError(403, 'PHONE_ACCOUNT_REQUIRED', 'API Key 登录不支持修改手机号密码')
    user, digest = identity
    service(request).change_password(user['id'], digest, body)
    response = Response(status_code=204)
    response.delete_cookie('reproproof_session', path='/')
    return response


@router.post('/logout', status_code=204)
def logout(request: Request, identity=Depends(current_identity)):
    from .http import COOKIE
    if getattr(request.state, 'access', None) is not None:
        request.app.state.sessions.logout(request.state.access)
    else:
        user, digest = identity
        service(request).logout(user['id'], digest)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path='/')
    return response
