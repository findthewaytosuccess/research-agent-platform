"""Optional, bounded Brave web search; results remain unverified search snippets.

Only the fixed API endpoint is contacted. Result URLs are displayed as external
leads, never fetched here, and are not evidence of having read a paper or page.
The caller must enforce the existing network/private-source scope before calling.
"""
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import os
import re
from urllib import error, parse, request


ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
MAX_BYTES = 1024 * 1024
TIMEOUT = 15
MAX_RESULTS = 12


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the subscription header to a redirected destination.
        return None


class _SnippetText(HTMLParser):
    _hidden = {"script", "style", "template", "iframe", "object", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self._hidden:
            self.hidden.append(tag)
        if tag in {"p", "br", "div", "li"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            # An unclosed or malformed active element is conservatively omitted.
            self.hidden = self.hidden[:self.hidden.index(tag)]
        if tag in {"p", "div", "li"}:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _text(value, maximum, secret):
    if not isinstance(value, str):
        return ""
    parser = _SnippetText()
    parser.feed(value[:32000])
    parser.close()
    text = " ".join("".join(parser.parts).split())
    text = "".join(ch for ch in text if ord(ch) >= 32 and ord(ch) != 127)
    return text.replace(secret, "[redacted]")[:maximum]


def safe_result_url(value):
    """Validate display links without resolving/fetching provider-returned hosts.

    Reject credentials, non-web schemes, local/reserved IP literals and local
    hostname forms. A permitted hostname is not a DNS or page-content attestation.
    """
    if (not isinstance(value, str) or not 1 <= len(value) <= 4096
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
            or any(ch in value for ch in "\\<>\"")):
        return None
    try:
        url = parse.urlsplit(value)
        if (url.scheme not in {"http", "https"} or not url.hostname
                or url.username is not None or url.password is not None
                or url.port not in {None, 80 if url.scheme == "http" else 443}):
            return None
        hostname = url.hostname.rstrip(".").lower()
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            hostname = hostname.encode("idna").decode("ascii")
            labels = hostname.split(".")
            if (len(hostname) > 253 or len(labels) < 2 or labels[-1].isdigit()
                    or labels[-1] in {"local", "localhost", "localdomain", "internal", "lan", "home", "test", "invalid", "example", "onion"}
                    or hostname.endswith(".home.arpa") or hostname == "home.arpa"
                    or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
                return None
        else:
            if not address.is_global or address.is_multicast:
                return None
        # Search responses must not turn credential-bearing links into artifacts.
        for key, _ in parse.parse_qsl(url.query, keep_blank_values=True, max_num_fields=100):
            normalized = re.sub(r"[^a-z0-9]", "", key.lower())
            if (normalized in {"key", "apikey", "token", "accesstoken", "idtoken", "password", "secret", "auth", "authorization", "signature", "credential"}
                    or normalized.startswith(("xamz", "xgoog"))):
                return None
        return value
    except (ValueError, UnicodeError):
        return None


def _failure(status, message, requests=1, http_status=None):
    detail = {"provider": "brave", "status": status, "message": message}
    if http_status is not None:
        detail["http_status"] = http_status
    return {"status": status, "results": [], "errors": [detail], "requests": requests}


def search_web(query, limit=5):
    """Return public web leads; no key means a zero-request not_configured result.

    Invalid caller input raises ValueError. Provider/configuration failures return
    structured outcomes so scholarly searches can continue independently.
    """
    if (not isinstance(query, str) or not 1 <= len(query.strip()) <= 600
            or len(query.split()) > 75 or "\x00" in query):
        raise ValueError("query must contain 1–600 characters and at most 75 words")
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise ValueError("limit must be an integer in [1,12]")
    query = " ".join(query.split())
    key = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
    if not key:
        return _failure("not_configured", "尚未配置 BRAVE_SEARCH_API_KEY；网页检索未执行。", requests=0)
    if len(key) > 4096 or any(not 33 <= ord(ch) <= 126 for ch in key):
        return _failure("auth_required", "BRAVE_SEARCH_API_KEY 配置格式无效。", requests=0)
    url = ENDPOINT + "?" + parse.urlencode({
        "q": query, "count": limit, "result_filter": "web",
        "text_decorations": "false", "spellcheck": "false",
    })
    req = request.Request(url, headers={
        "Accept": "application/json", "Accept-Encoding": "identity",
        "User-Agent": "ReproProof-resource-search/1.0", "X-Subscription-Token": key,
    })
    try:
        with request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT) as response:
            length = response.headers.get("Content-Length")
            if length is not None and (not str(length).isdigit() or int(length) > MAX_BYTES):
                return _failure("invalid_response", "网页检索响应大小无效或超过 1 MiB。")
            raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return _failure("invalid_response", "网页检索响应超过 1 MiB。")
        data = json.loads(raw.decode("utf-8"))
    except error.HTTPError as exc:
        code = exc.code
        exc.close()
        if code in {401, 403}:
            return _failure("auth_required", "Brave 拒绝访问，请检查 API key 与服务权限。", http_status=code)
        if code == 429:
            return _failure("rate_limited", "Brave 请求频率或额度受限；本轮未自动重试。", http_status=code)
        if code >= 500 or code in {408, 504}:
            return _failure("connection_error", "Brave 服务暂时不可用。", http_status=code)
        return _failure("invalid_response", "Brave 未返回可用检索响应；未跟随重定向。", http_status=code)
    except (OSError, http.client.HTTPException):
        return _failure("connection_error", "网页检索连接失败或超时。")
    except (ValueError, UnicodeError, RecursionError):
        return _failure("invalid_response", "网页检索返回了无法解析的响应。")
    if not isinstance(data, dict) or data.get("error"):
        return _failure("invalid_response", "网页检索响应结构无效。")
    web = data.get("web")
    if web is None and data.get("type") == "search":
        return {"status": "no_results", "results": [], "errors": [], "requests": 1}
    if not isinstance(web, dict) or not isinstance(web.get("results"), list):
        return _failure("invalid_response", "网页检索响应缺少 web.results 列表。")
    results, seen = [], set()
    for item in web["results"][:20]:
        if not isinstance(item, dict):
            continue
        link = safe_result_url(item.get("url"))
        title = _text(item.get("title"), 500, key)
        if not link or not title or key in link or link in seen:
            continue
        seen.add(link)
        results.append({"title": title, "url": link,
                        "snippet": _text(item.get("description"), 2000, key),
                        "provider": "brave", "evidence_level": "search_snippet"})
        if len(results) == limit:
            break
    if web["results"] and not results:
        return _failure("invalid_response", "网页检索结果没有可用的公开网页链接。")
    return {"status": "ok" if results else "no_results", "results": results,
            "errors": [], "requests": 1}
