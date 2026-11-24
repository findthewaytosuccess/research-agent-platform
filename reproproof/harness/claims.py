"""Audit explicit cross-study generalizations against the selected revision's quotes."""

import re


def needs_scope_check(goal, quotes):
    return bool(
        quotes
        and re.search(
            r"所有数据集|普遍优于|总是更好|稳定优于|公平排名|所有任务|across all datasets|universally better",
            goal,
            re.I,
        )
    )


def assess_claims(claims, quotes):
    indexed = {q["evidence"]: q for q in quotes}
    rows = []
    for claim in claims if isinstance(claims, list) else []:
        if not isinstance(claim, dict):
            continue
        refs = claim.get("evidence_refs")
        status = claim.get("support_status")
        if status not in {"supported", "partial", "contradicted", "insufficient"}:
            status = "insufficient"
        if (
            not isinstance(refs, list)
            or not refs
            or any(not isinstance(r, str) or r not in indexed for r in refs)
        ):
            refs, status = [], "insufficient"
        text = claim.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        scope = claim.get("conditions")
        if not isinstance(scope, str) or not scope.strip():
            status = "insufficient"
        rows.append(
            dict(
                text=text,
                conditions=scope,
                support_status=status,
                evidence_refs=refs,
                sources=[indexed[r] for r in refs],
            )
        )
    return rows
