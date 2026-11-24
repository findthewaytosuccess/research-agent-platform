"""Immutable model authorization propagated with each request and background job."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
import os
import threading

from .service import AuthError

active_access = ContextVar('application_access', default=None)
_web_lifespans = 0
_web_lock = threading.Lock()


def model_sessions_required():
    with _web_lock:
        return _web_lifespans > 0


@contextmanager
def authenticated_runtime():
    """Fail closed if a library loses ContextVars inside a web server worker."""
    global _web_lifespans
    with _web_lock:
        _web_lifespans += 1
    try:
        yield
    finally:
        with _web_lock:
            _web_lifespans -= 1


@dataclass(frozen=True)
class Access:
    principal_id: str
    login_type: str
    provider: str
    model: str
    session_hash: str = field(repr=False)
    credential_ref: str | None = field(default=None, repr=False)
    admin: bool = False
    authority: object = field(default=None, repr=False, compare=False)

    @property
    def workbench_model(self):
        if self.provider == 'local' and os.getenv('REPROPROOF_NO_LOCAL_MODELS') == '1':
            return dict(provider='offline', id='离线')
        return dict(provider=self.provider, id=self.model)

    def snapshot(self):
        return dict(principal_id=self.principal_id, login_type=self.login_type,
                    provider=self.provider, model=self.model, session_hash=self.session_hash,
                    credential_ref=self.credential_ref, admin=self.admin)

    def credential(self):
        if self.authority is None:
            raise AuthError(401, 'UNAUTHENTICATED', '请重新登录')
        return self.authority.model_credential(self)


@contextmanager
def bound(access):
    token = active_access.set(access)
    try:
        yield access
    finally:
        active_access.reset(token)


def provider_for(requested='auto'):
    access = active_access.get()
    if access is None:
        return requested  # Explicitly trusted CLI/test execution, no HTTP bypass.
    if requested == 'offline':
        return requested
    if requested not in ('auto', access.provider):
        raise AuthError(403, 'MODEL_FORBIDDEN', '当前登录方式无权使用该模型')
    model = access.workbench_model
    if requested == 'local' and model['provider'] == 'offline':
        raise AuthError(503, 'MODEL_DISABLED', '本次服务已停用本地模型，当前手机号账号可使用离线模式')
    return model['provider']


def remote_available():
    access = active_access.get()
    return access.provider == 'deepseek' if access else bool(os.getenv('DEEPSEEK_API_KEY') or os.getenv('DEEPSEEK_APIKEY'))


def normalize_payload(value):
    access = active_access.get()
    if not access or not isinstance(value, dict):
        return value
    value = dict(value)
    for name in ('provider', 'model_profile'):
        if name in value:
            value[name] = provider_for(value[name] or 'auto')
    if 'intent_provider' in value:
        if value['intent_provider'] == 'jev':
            raise AuthError(403, 'MODEL_FORBIDDEN', '当前会话仅使用登录方式授权的模型')
        if value['intent_provider'] == 'auto':
            value['intent_provider'] = 'model'
    if isinstance(value.get('request'), dict):
        value['request'] = normalize_payload(value['request'])
    return value


class ContextExecutor(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs):
        context = copy_context()
        return super().submit(context.run, fn, *args, **kwargs)


class SharedExecutor:
    """A workspace may close without shutting down the application-wide pool."""
    def __init__(self, pool):
        import threading
        self.pool = pool
        self.pending = set()
        self.lock = threading.Lock()

    def submit(self, fn, /, *args, **kwargs):
        future = self.pool.submit(fn, *args, **kwargs)
        with self.lock:
            self.pending.add(future)
        def finished(done):
            with self.lock:
                self.pending.discard(done)
        future.add_done_callback(finished)
        return future

    def shutdown(self, wait=True):
        if wait:
            from concurrent.futures import wait as await_futures
            with self.lock:
                pending = tuple(self.pending)
            await_futures(pending)
