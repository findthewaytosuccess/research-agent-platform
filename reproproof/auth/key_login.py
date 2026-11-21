"""DeepSeek authentication uses a fixed endpoint; credentials never enter reports."""
import httpx
from .service import AuthError


def verify_key(api_key):
    try:
        with httpx.Client(timeout=12, follow_redirects=False, trust_env=False) as client:
            response = client.get('https://api.deepseek.com/models',
                                  headers={'Authorization': 'Bearer ' + api_key})
            if response.status_code in (401, 403):
                raise AuthError(401, 'INVALID_API_KEY', 'DeepSeek API Key 无效或已被撤销')
            if response.status_code == 429:
                raise AuthError(503, 'PROVIDER_BUSY', 'DeepSeek 暂时限流，请稍后验证')
            if response.status_code != 200 or len(response.content) > 1024 * 1024:
                raise AuthError(503, 'PROVIDER_UNAVAILABLE', '暂时无法验证 DeepSeek 凭据')
            body = response.json()
            models = [v['id'] for v in body.get('data', []) if isinstance(v, dict)
                      and isinstance(v.get('id'), str) and 0 < len(v['id']) <= 160]
            if not models:
                raise AuthError(403, 'NO_AVAILABLE_MODELS', '此凭据没有可用的 DeepSeek 模型')
            return list(dict.fromkeys(models))
    except (httpx.HTTPError, ValueError, TypeError):
        raise AuthError(503, 'PROVIDER_UNAVAILABLE', '暂时无法连接 DeepSeek，请稍后重试') from None
