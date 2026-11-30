"""Choose the next evidence operation for an explicit literature-choice task."""

from ..analyst.materials import paper_priority


def next_evidence_action(
    question, pool, cards, records, can_search, reads_left, reviewed, acquirable, *, finite=False
):
    def use(tool, gap, args=None):
        return {"action": "use", "id": tool, "gap": gap, "reason": gap}, args

    ranked = sorted(pool, key=lambda p: paper_priority(p, question), reverse=True)
    searches = [r for r in records if r["tool"] == "research.search"]
    current = tuple(r["ref"] for r in records if r.get("ref"))
    read_scope=all(p["id"] in cards for p in ranked if p.get("text") and p["access_level"]!="metadata")
    if any(c.get("facts") for c in cards.values()) and current not in reviewed and (not finite or read_scope):
        return {
            "action": "finish",
            "conclusion": "Resolve the question from the registered quotations.",
        }, None
    unread = [
        p
        for p in ranked
        if p.get("text") and p["access_level"] != "metadata" and p["id"] not in cards
    ]
    if unread and reads_left > 0:
        return use(
            "research.read",
            "Locate the decisive passage",
            {"focus": {p["id"]: question[:500] for p in unread[: min(2, reads_left)]}},
        )
    from .reading import passages

    further = {}
    for paper in ranked:
        pid = paper["id"]
        card = cards.get(pid)
        if not card or paper["access_level"] != "fulltext" or reads_left <= 0:
            continue
        previous_reads = sum(
            pid in r["arguments"].get("focus", {})
            for r in records
            if r["tool"] == "research.read"
        )
        if previous_reads != 1:
            continue
        focus = (
            question[:400]
            + " Results, tables, supplementary observations, measurements and exact conditions."
        ).strip()
        if passages(paper["text"], focus, limit=1, seen=card.get("inspected", [])):
            further[pid] = focus
        if len(further) >= min(2, reads_left):
            break
    if further:
        return use(
            "research.read",
            "Read previously uninspected result sections for the missing evidence",
            {"focus": further},
        )
    attempted = {
        p
        for r in records
        if r["tool"] == "research.acquire"
        for p in r["arguments"].get("papers", [])
    }
    acquire = [
        p["id"]
        for p in ranked
        if p["access_level"] != "fulltext"
        and p["id"] not in attempted
        and p["id"] in acquirable
    ]
    last = records[-1]["tool"] if records else None
    retry = can_search and len(searches) < 3
    if acquire and reads_left > 0 and (last != "research.acquire" or not retry):
        return use(
            "research.acquire",
            "Acquire a more complete source",
            {"papers": acquire[:2]},
        )
    if retry:
        return use(
            "research.search",
            "Locate a primary paper"
            if not searches
            else "Earlier candidates did not establish the answer. Search using a different formulation.",
        )
    gap = (
        "未取得符合主题的论文。"
        if not pool
        else "候选论文没有可读正文或摘要。"
        if not any(p.get("text") for p in pool)
        else "可读原文尚未提供区分选项的关键证据。"
    )
    return {"action": "finish", "remaining": gap, "conclusion": gap}, None
