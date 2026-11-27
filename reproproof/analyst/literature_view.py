"""Reader-facing literature summaries built from the papers in one published revision."""

import json
import re
from difflib import SequenceMatcher
from urllib.parse import quote

from ..paper_access import build_access_options

COLLECTION = re.compile(
    r"调研|文献检索|文献清单|(?:搜集|收集|查找|搜寻|整理|推荐|查一?下|找一?些|检索|搜索).{0,80}(?:论文|文献|研究)"
    r"|(?:find|collect|survey|search for|list)\b.{0,45}\b(?:papers|studies|literature)",
    re.I,
)
NUMBER = re.compile(r"[（(](\d{1,2})[)）]\s*")
CITATIONS = re.compile(r"[（(]([a-f0-9-]{8,36}(?:\s*[,，、]\s*[a-f0-9-]{8,36})*)[)）]", re.I)


def source_link(paper):
    public = next(
        (item["url"] for item in build_access_options(paper) if item["kind"] == "publisher"), None
    )
    arxiv = paper.get("arxiv_id") or ""
    if not public and re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", arxiv):
        public = "https://arxiv.org/abs/" + arxiv
    if public:
        return quote(public, safe=":/?&=%+#;,@~.-_")
    return None


def literal(text):
    return re.sub(r"([\\\[\]*\x60])", r"\\\1", " ".join(str(text).split()))


def reference(paper):
    title = literal(paper.get("title") or "未提供题名")
    level = {"fulltext": "全文", "abstract": "摘要", "metadata": "题录"}.get(
        paper.get("access_level"), "题录"
    )
    url = source_link(paper)
    if url:
        title = f"[{title}]({url})"
    meta = [str(paper["year"])] if isinstance(paper.get("year"), int) else []
    meta.append(level)
    if not url:
        meta.append("未登记公开链接")
    return title + " · " + " · ".join(meta)


def _numbered_summary(answer, papers):
    """Match older inline lists by their evidence rather than assuming the list order."""
    marks = list(NUMBER.finditer(answer))
    if len(marks) != len(papers) or [int(m[1]) for m in marks] != list(range(1, len(papers) + 1)):
        return None
    owners = {}
    for pid, paper in papers.items():
        for fact in paper.get("facts", {}).values():
            for field in ("evidence_id", "child_evidence_id"):
                eid = fact.get(field)
                if eid:
                    for key in (eid, eid[:8]):
                        owners.setdefault(key, set()).add(pid)
    ordered = {}
    tail = ""
    for i, mark in enumerate(marks):
        chunk = answer[mark.end() : marks[i + 1].start() if i + 1 < len(marks) else len(answer)].strip(
            " ；;"
        )
        citations = list(CITATIONS.finditer(chunk))
        if not citations:
            return None
        ids = [v.strip() for m in citations for v in re.split(r"[,，、]", m[1])]
        if any(v not in owners for v in ids):
            return None
        matching = set.union(*(owners[v] for v in ids))
        if len(matching) != 1:
            return None
        pid = matching.pop()
        if pid in ordered:
            return None
        if i == len(marks) - 1:
            tail = chunk[citations[-1].end() :].lstrip("。；; \n")
            chunk = chunk[: citations[-1].end()]
        note = CITATIONS.sub("", chunk).strip()
        prefix, dash, rest = note.partition("——")
        if (
            dash
            and SequenceMatcher(
                None, prefix.strip("《》 ").casefold(), papers[pid].get("title", "").casefold()
            ).ratio()
            >= 0.6
        ):
            note = rest.strip()
        ordered[pid] = note
    intro = answer[: marks[0].start()].rstrip("：: \n")
    return ordered, tail, intro


def collection_answer(answer, papers, *, prose=lambda text: text, escape_html=lambda text: text):
    """Generate Markdown; only registered metadata can supply the paper links."""
    if not papers:
        return answer
    legacy = _numbered_summary(answer, papers)
    if legacy:
        notes, overview, intro = legacy
    else:
        notes = {}
        overview = answer
    lines = [prose(intro) if legacy and intro else f"本轮整理了 {len(papers)} 篇文献。"]
    if overview and not legacy:
        lines += ["", prose(overview)]
    for i, pid in enumerate(notes or papers, 1):
        paper = papers[pid]
        lines += ["", f"### {i}. {escape_html(reference(paper))}"]
        facts = paper.get("facts", {})
        note = notes.get(pid) or next(
            (
                facts[k]["value"]
                for k in ("relevance", "mechanism", "problem", "results")
                if facts.get(k, {}).get("value")
            ),
            "",
        )
        if note:
            lines.extend(["", escape_html(literal(note))])
    if legacy and overview:
        lines += ["", "**覆盖范围与缺口**", "", prose(overview)]
    return "\n".join(lines)


def is_collection(request):
    goal = (request.get("constraints") or {}).get("followup") or request.get("question", "")
    return bool(COLLECTION.search(goal))


def chat_answer(state):
    if state.get("decision"):
        return state["decision"]["text"]
    answer = state.get("findings", {}).get("answer") or "本次资料仍不足。"
    method_review = state.get("method_review") or {}
    if method_review.get("comparison") and not state.get("pilot"):
        from ..method_comparison import format_methods
        comparison = method_review["comparison"]
        lines = [format_methods(comparison)]
        included = {row["document_id"] for row in comparison["methods"]}
        others = [reference(p) for pid, p in state.get("papers", {}).items() if pid not in included]
        if others:
            lines.extend(["### 其他已取阅文献", "\n".join("- " + r for r in others)])
        if method_review.get("gap"):
            lines.append("还需核对：" + literal(method_review["gap"]))
        if state.get("status") != "completed":
            gaps = [g["text"] for g in state.get("findings", {}).get("gaps", []) if g.get("text")]
            lines.append("尚未完成的核验：" + literal(" ".join(gaps) or "完整研究目标仍待复核。"))
        return "\n\n".join(lines)
    if state.get("papers") and is_collection(state.get("request", {})) and not state.get("pilot"):
        return collection_answer(answer, state["papers"])
    return answer


def present_history(server, chat):
    """Project archived replies from the revision linked to this assistant message."""
    for message in chat.get("messages", []):
        result = message.get("result") or {}
        if message.get("role") != "assistant" or result.get("literature_view"):
            continue
        sid, revision = result.get("session_id"), result.get("revision")
        if not (re.fullmatch(r"[a-f0-9]{32}", sid or "") and re.fullmatch(r"rev-[a-f0-9]{12}", revision or "")):
            continue
        with server.conversation.mem.db() as db:
            task = db.execute(
                "SELECT id,request FROM cm_task WHERE chat=? AND sid=? AND revision=? AND assistant_id=?",
                (chat["id"], sid, revision, message["id"]),
            ).fetchone()
        if not task or (message.get("job_id") != task["id"] and
                        (message.get("job_id") is not None or task["request"] is not None)):
            continue
        folder = server.out / "deep-research" / sid / revision
        try:
            request = json.loads((folder / "request.json").read_bytes())
            if not is_collection(request):
                continue
            findings = json.loads((folder / "findings.json").read_bytes())
            answer = findings.get("answer") or ""
            content = message.get("content", "")
            if (answer and "literature_only_answer" not in findings
                    and (content == answer or content.startswith(answer + "\n"))):
                papers = json.loads((folder / "papers.json").read_bytes())
                message["content"] = collection_answer(answer, papers) + content[len(answer):]
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            continue  # Older workspaces may contain only the original message.
