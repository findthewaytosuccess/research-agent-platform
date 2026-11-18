"""Render resource leads separately from acquired scholarly evidence."""
from urllib.parse import quote

from .web_search import safe_result_url


ACCESS_LABELS = {
    "fulltext_acquired": "已取得并验证正文",
    "abstract_only": "当前仅取得摘要",
    "metadata_only": "当前仅取得题录",
    "access_failed": "全文获取暂未成功",
}
WEB_LABELS = {
    "ok": "已取得网页线索",
    "no_results": "本轮未找到网页线索",
    "not_configured": "未配置网页检索服务，本轮未执行网页搜索",
    "rate_limited": "网页检索服务限流或额度不足",
    "auth_required": "网页检索服务需要检查配置",
    "connection_error": "网页检索连接失败",
    "invalid_response": "网页检索未返回有效结果",
    "invalid_request": "网页检索条件超出服务限制",
}


def _label(value):
    # Keep source data from creating new Markdown structure.
    return " ".join(str(value or "").split()).replace("[", "(").replace("]", ")")


def _link(label, url):
    safe = safe_result_url(url)
    if not safe:
        return None
    return f"[{_label(label)}]({quote(safe, safe=':/?=&%#@+;,~-._')})"


def web_search_lines(result):
    if not result:
        return []
    lines = ["", "## 网页检索线索", "", WEB_LABELS.get(result.get("status"), "网页检索状态待核实") + "。",
             "网页搜索摘要只用于寻找项目、代码或资料入口；未作为论文正文或科学结论的证据。", ""]
    for item in result.get("results", [])[:12]:
        link = _link(item.get("title"), item.get("url"))
        if link:
            lines.append("- " + link + "：" + _label(item.get("snippet")))
    for error in result.get("errors", []):
        if error.get("status") != "not_configured":
            lines.append("- " + _label(error.get("message")))
    return lines


def paper_access_lines(paper):
    lines = []
    acquisition = paper.get("acquisition") or {}
    if acquisition:
        label = ACCESS_LABELS.get(acquisition.get("status"), "获取状态待核实")
        lines.append("  - 全文获取：" + label + "。" + _label(acquisition.get("reason")))
        if acquisition.get("verified_format"):
            lines.append("  - 已验证格式：" + _label(acquisition["verified_format"]))
    options = paper.get("access_options", [])
    links = [_link(option.get("label"), option.get("url")) for option in options[:24]]
    links = [link for link in links if link]
    if links:
        lines.append("  - 访问入口：" + " · ".join(links))
    if paper.get("access_level") != "fulltext" and any(option.get("requires_auth") for option in options):
        lines.append("  - 学校访问：请在已登录的浏览器中确认订阅权限，取得论文后通过附件导入并使用本地或离线模型阅读。入口链接本身不表示已获得权限或全文。")
    return lines
