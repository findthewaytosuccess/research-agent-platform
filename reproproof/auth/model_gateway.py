"""Resolve model credentials from the initiating application session."""
from dataclasses import dataclass, field
from contextlib import contextmanager
import os
import threading

from .access import active_access, model_sessions_required, provider_for
from .service import AuthError

_slots = {}
_slot_lock = threading.Lock()


@contextmanager
def model_slot(provider):
    variable = 'QWEN_MAX_CONCURRENT' if provider == 'local' else 'DEEPSEEK_MAX_CONCURRENT'
    capacity = int(os.getenv(variable, '2' if provider == 'local' else '8'))
    if not 1 <= capacity <= 64:
        raise ValueError(variable + ' must be between 1 and 64')
    with _slot_lock:
        slot = _slots.setdefault((provider, capacity), threading.BoundedSemaphore(capacity))
    if not slot.acquire(timeout=5):
        raise AuthError(429, 'MODEL_BUSY', '模型当前繁忙，请稍后重试')
    try:
        yield
    finally:
        slot.release()


@dataclass(frozen=True)
class ModelConnection:
    provider: str
    model: str
    url: str
    key: str = field(repr=False)

    @property
    def base_url(self):
        return self.url.removesuffix('/chat/completions')


def connection_settings(provider):
    from ..planner import PlanError, local_chat_url
    access = active_access.get()
    if access is None and model_sessions_required():
        raise AuthError(401, 'TASK_AUTH_REQUIRED', '模型调用缺少原始任务授权，请重新提交')
    provider = provider_for(provider)
    if provider == 'deepseek':
        key = access.credential() if access else (os.getenv('DEEPSEEK_API_KEY', '').strip() or os.getenv('DEEPSEEK_APIKEY', '').strip())
        if not key:
            raise PlanError('DEEPSEEK_API_KEY / DEEPSEEK_APIKEY is missing; no remote request was made')
        model = access.model if access else os.getenv('DEEPSEEK_MODEL', 'deepseek-flash')
        return ModelConnection(provider, model, 'https://api.deepseek.com/chat/completions', key)
    if provider == 'local':
        if os.getenv('REPROPROOF_NO_LOCAL_MODELS') == '1':
            if access:
                raise AuthError(503, 'MODEL_DISABLED', '本次工作台已停用 Qwen，可使用离线模式')
            raise PlanError('本次服务已停用本地模型')
        model = access.model if access else os.getenv('LOCAL_MODEL_NAME', '').strip()
        if not model or not os.getenv('LOCAL_MODEL_NAME', '').strip():
            if access:
                raise AuthError(503, 'MODEL_NOT_CONFIGURED', '管理员尚未配置服务端 Qwen 模型')
            raise PlanError('set LOCAL_MODEL_NAME to the served model identifier')
        key = access.credential() if access else os.getenv('LOCAL_API_KEY', '')
        return ModelConnection(provider, model, local_chat_url(os.getenv('LOCAL_BASE_URL') or 'http://127.0.0.1:8000/v1'), key)
    raise PlanError('invalid live provider')
