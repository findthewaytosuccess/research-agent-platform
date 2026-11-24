"""Render resource leads separately from acquired scholarly evidence."""
import re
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


def scholarly_source_notice(outcomes):
    labels = {"arxiv": "arXiv", "europepmc": "Europe PMC", "crossref": "Crossref", "openalex": "OpenAlex"}
    reasons = {"rate_limited": "限流", "connection_error": "连接中断或超时", "auth_required": "需要认证",
               "access_denied": "访问受限", "invalid_response": "返回数据异常"}
    unavailable = [labels[s["provider"]] + "（" + reasons.get(s["status"], "请求失败") + "）"
                   for s in outcomes if s.get("provider") in labels and s.get("status") not in {"ok", "no_results"}]
    return "本轮未能检索的来源：" + "、".join(unavailable) + "。" if unavailable else ""


def _source_excerpt(document, hits, wanted):
    from .papers import _terms
    if document["access_level"] == "metadata":
        return None
    abstract = document.get("abstract")
    passages = [abstract] if abstract else [h["text"] for h in hits if h["document_id"] == document["id"]]
    sentences = []
    for passage in passages:
        text = " ".join(re.sub(r"\[P\d+:L\d+\]", " ", passage).split())
        for sentence in re.split(r"(?<=[。！？])|(?<=[.!?])\s+", text):
            if len(sentence) >= 16 and not sentence.casefold().startswith(document["title"].casefold()):
                sentences.append(sentence)
    if not sentences:
        return None

    def rank(sentence):
        method = re.search(r"\b(?:using|used|measured|measurements?|experiment(?:s|al)?|simulat(?:ed|ions?)|"
                           r"investigat(?:e|ed)|tested|evaluated|compared|predicted|presents?|found)\b|采用|测量|实验|模拟|观察到",
                           sentence, re.I)
        return bool(method), len(wanted & _terms(sentence))

    excerpt = max(sentences, key=rank)
    label = "摘要" if abstract or document["access_level"] == "abstract" else "全文"
    return label + "摘录：" + excerpt[:320] + ("…" if len(excerpt) > 320 else "")


def offline_search_answer(topic, documents, hits, comparisons, providers):
    """Present topic-screened papers with excerpts from recorded abstracts or retrieved passages."""
    from .analyst.literature_view import literal, reference
    from .papers import _terms

    notice = scholarly_source_notice(providers)
    label = literal(topic)
    if not documents:
        return "\n\n".join(filter(None, [
            f"本轮没有取得与「{label}」匹配的文献。可以换用同义检索词，或提供已知论文的 DOI。",
            notice,
        ]))
    lines = [f"检索主题：**{label}**。本轮列出 {len(documents)} 篇文献。"]
    method_quotes = {s["document_id"]: ev["quote"] for c in comparisons
                     for s, ev in zip(c.get("methods", []), c["evidence"])}
    wanted = _terms(topic)
    for number, doc in enumerate(documents, 1):
        lines.extend(["", f"### {number}. {reference(doc)}"])
        excerpt = ("方法原文：" + re.sub(r"\[P\d+:L\d+\]\s*", "", method_quotes[doc["id"]])
                   if doc["id"] in method_quotes else _source_excerpt(doc, hits, wanted))
        if excerpt:
            lines.extend(["", literal(excerpt)])

    if comparisons:
        excerpts_only = all(c.get("grounding", {}).get("status") == "method_excerpts_only" for c in comparisons)
        if excerpts_only:
            lines.extend(["", f"已定位 {len(method_quotes)} 篇论文的方法原句。跨论文的解释仍待核对，可用 DeepSeek Key 登录后继续比较。"])
        else:
            lines.extend(["", "### 证据比较", ""])
            lines.extend(c["statement"] for c in comparisons)
    elif not hits:
        lines.extend(["", "目前没有可用于方法比较的检索片段。需要补入含研究方法和结果的摘要或全文。"])
    else:
        lines.extend(["", "当前为离线摘录模式。比较各研究的方法、测试条件和证据缺口，可用 DeepSeek Key 登录后继续调研。"])
    if notice:
        lines.extend(["", notice])
    return "\n".join(lines)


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
        lines.append("  - 学校访问入口不表示已获得权限或全文。请在浏览器核对订阅，取得 PDF 后在对应文库条目点击「补入已取得的 PDF」。")
    return lines
