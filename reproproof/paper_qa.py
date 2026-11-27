"""Host-bound question answering over authorized, versioned paper text."""

import hashlib
import re
from urllib.parse import quote as urlquote

from .source_spans import blocks, locate, context_span
from .rag import _tokens
from .literature_answer import supported_option


def windows(spec, papers, capacity=18000):
    """Select whole blocks. Coverage refers to the exact characters sent for independent review."""
    terms = set(_tokens(spec["question"]))
    groups = []
    for paper in papers:
        text = paper.get("text") or ""
        if (
            paper.get("access_level") not in {"fulltext", "abstract"}
            or not text.strip()
        ):
            continue
        sections = []
        for i, (a, b) in enumerate(blocks(text, 1500)):
            body = text[a:b]
            priority = sum(1 for t in set(_tokens(body)) if t in terms)
            if any(x < b and y > a for x, y in paper.get("read_spans", [])):
                priority += 16
            sections.append((priority, i, a, b, body))
        groups.append((paper, sections))
    selected = []
    size = 0
    order = sorted(
        (
            (score, i, p["id"], p, a, b, body)
            for p, ls in groups
            for score, i, a, b, body in ls
        ),
        key=lambda r: (-r[0], r[1], r[2]),
    )
    for _, i, pid, p, a, b, body in order:
        # Include overhead for IDs/coordinates in the assembler's conservative byte bound.
        cost = len(body.encode()) + 110
        if size + cost > capacity:
            continue
        size += cost
        selected.append(dict(source=pid, start=a, end=b, text=body, index=i))
    # Most relevant first, so budget fitting can discard a tail without losing the reader's evidence.
    paper_keys = {p["id"]: i for i, (p, _) in enumerate(groups, 1)}
    for r in selected:
        r["id"] = f"E{paper_keys[r['source']]}_{r['start']}"
    lens = {p["id"]: len(p["text"]) for p, _ in groups}
    complete = (
        bool(lens)
        and len(groups) == len(papers)
        and all(
            sum(w["end"] - w["start"] for w in selected if w["source"] == k) == length
            for k, length in lens.items()
        )
    )
    return selected, complete


INSTRUCTION = """You are the independent scientific evidence reviewer. Return exactly one JSON object, with no outside text.
Resolve the scientific_question using only the original windows from these named papers. Decide the proposition's relation independently of any candidate draft.
Check the subject, measured outcome, condition/state, comparator, units, time, polarity, and contrary evidence in other relevant sources.
A deletion/perturbation result does not establish a structural mechanism; a missing mention is not demonstrated absence.
For a classification return relation supports, refutes or uncertain. Uncertain means the examined set cannot establish either polarity; use neutral only when its full finite scope was supplied.
For a choice choose the letter whose meaning is actually supported. For free QA give the shortest self-contained answer in the requested language (names, values, or yes/no); no citation tokens in answer.
Use stance answered, partial, abstained or unanswerable. Unanswerable is for a fully examined finite paper with no answer; do not use it for an incomplete search or an unread paper.
Use evidence_kind direct, explicit_absence, exhaustive_list, mixed, or gap. For an exclusion, inspect the complete list, table headings, conditions and footnotes. Include a short literal quote or an entire short window for each citation.
Return {stance,relation,choice,answer,scope_match:boolean,conflict:boolean,evidence_kind,conditions:string,gap:string,citations:[{id:"window ID",quote:"literal text"}]}."""


def checked_label(assessment, candidate, question, choices, source_hashes=None):
    """A verifiable relation is bound to the exact proposition and offered label semantics."""
    from .research_question import task

    requested = task(question)
    return bool(
        isinstance(assessment, dict)
        and assessment.get("schema_version") == 2
        and assessment.get("question_hash")
        == fingerprint(requested["question"], choices)
        and assessment.get("evidence_checks", {}).get("label_supported") is True
        and (
            source_hashes is None
            or source_hashes == assessment["evidence_checks"].get("source_hashes")
        )
        and assessment.get("stance") == "answered"
        and assessment.get("choice") == candidate
        and candidate in choices
    )


def fingerprint(question, choices):
    import json

    return hashlib.sha256(
        json.dumps([question, choices], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def result(
    spec,
    stance,
    *,
    label=None,
    short="",
    citations=(),
    reviewed=(),
    checks=None,
    gap="",
    failure=None,
):
    usable = stance in {"answered", "unanswerable"}
    opts = spec["choices"]
    letter = label if label in opts else None
    if opts and stance == "abstained":
        from .literature_answer import _INSUFFICIENT

        letter = next((k for k, v in opts.items() if _INSUFFICIENT.fullmatch(v)), None)
    terminal = letter if opts else short if usable else ""
    if stance == "unanswerable":
        terminal = spec["unanswerable"] or (
            "资料中未报告" if spec["language"] == "Chinese" else "Unanswerable"
        )

    def reference(c):
        url = c.get("url") or ""
        token = c.get("evidence_id") or c["source"]
        return (
            f"[{token}]({urlquote(url, safe=':/?#=&@+%')})"
            if re.fullmatch(r"https?://[^\s<>]+", url, re.I)
            else f"[{token}]"
        )

    main = (
        opts.get(letter, short)
        if stance == "answered"
        else terminal
        if stance == "unanswerable"
        else gap or "Evidence remains insufficient."
    )
    pieces = [main]
    if citations:
        pieces.append(" · ".join(reference(c) for c in citations))
    if terminal and (spec["final_line"] or opts):
        pieces.append(
            ("最终答案：" if spec.get("final_prefix") == "zh" else "Final answer: ")
            + terminal
        )
    return dict(
        schema_version=2,
        question_hash=fingerprint(spec["question"], opts),
        execution_status="failed" if failure else "completed",
        goal_status=stance,
        stance=stance,
        choice=letter,
        answer=dict(
            kind="classification"
            if spec["relations"]
            else "choice"
            if opts
            else "free",
            label=(
                re.split(r"\s*\(", opts[letter], 1)[0].strip()
                if spec["relations"]
                else opts[letter]
            )
            if letter and stance == "answered"
            else None,
            text=short if usable or stance == "partial" else "",
        ),
        evidence_checks=checks
        or dict(source_located=False, scope_reviewed=False, label_supported=False),
        reviewed_sources=list(reviewed),
        evidence=list(citations),
        citations=list(citations),
        failure=failure,
        gap=gap,
        text="\n\n".join(filter(None, pieces)),
    )


def resolve(spec, papers, *, finite, call, register=None, capacity=18000):
    selected, complete = windows(spec, papers, capacity)
    by_id = {w["id"]: w for w in selected}
    docs = {p["id"]: p for p in papers}
    reviewed = sorted({w["source"] for w in selected})
    checks = dict(
        source_located=False,
        scope_reviewed=False,
        label_supported=False,
        finite_scope=finite,
        complete_text=complete,
        source_hashes={
            p["id"]: hashlib.sha256(p["text"].encode()).hexdigest()
            for p in papers
            if p.get("text")
        },
    )

    def finish(stance, **k):
        return result(spec, stance, reviewed=reviewed, checks=checks, **k)

    if not selected:
        return finish("abstained", gap="没有取得可核对的来源正文。")
    payload = dict(
        scientific_question=spec["question"],
        language=spec["language"],
        choices=spec["choices"],
        formal_relations=spec["relations"],
        finite_scope=finite,
        complete_text=complete,
        sources=[
            {k: p.get(k) for k in ("id", "title", "version", "access_level")}
            for p in papers
        ],
        windows=selected,
    )
    # Legacy verifier clients can identify an original span using the same window ID.
    payload["quotes"] = [
        dict(evidence=w["id"], title=docs[w["source"]]["title"]) for w in selected
    ]
    from .context_assembler import estimated_input, encoded, SYSTEM

    def bound():
        return (
            estimated_input(
                [
                    {"role": "system", "content": SYSTEM + INSTRUCTION},
                    {"role": "user", "content": encoded(payload)},
                ]
            )
            + 1600
        )

    while selected and bound() > capacity:
        dropped = selected.pop()
        by_id.pop(dropped["id"])
        payload["quotes"].pop()
        complete = False
        payload["complete_text"] = False
        checks["complete_text"] = False
    reviewed = sorted({w["source"] for w in selected})
    if not selected:
        return finish(
            "partial",
            gap="Available context cannot hold an adequate original evidence window.",
        )
    verdict = call("verify_conclusion", INSTRUCTION, payload, 1400)

    def missing(v):
        return isinstance(v, dict) and (
            v.get("stance") in {"partial", "abstained", "unanswerable"}
            or (
                not spec["choices"]
                and bool(
                    re.search(
                        r"^(?:not (?:given|reported|specified)|(?:the (?:paper|text|authors?)|it) (?:does not|do not|did not|never) (?:mention|provide|report|specify)|unanswerable)",
                        str(v.get("answer") or ""),
                        re.I,
                    )
                )
            )
        )

    if finite and not complete and missing(verdict):
        all_windows, _ = windows(spec, papers, 10**9)
        sent = set(by_id)
        last = verdict
        for wave in range(2):
            available = getattr(call, "__self__", None)
            cap = min(
                capacity,
                (available.limit["total_tokens"] - available.tokens)
                if hasattr(available, "limit")
                else capacity,
            )
            batch = []
            used = 2500
            for w in all_windows:
                if w["id"] in sent:
                    continue
                cost = len(encoded(w).encode()) + 160
                if used + cost <= cap:
                    batch.append(w)
                    used += cost
            if not batch:
                break
            supplemental = {
                **payload,
                "windows": batch,
                "quotes": [
                    {"evidence": w["id"], "title": docs[w["source"]]["title"]}
                    for w in batch
                ],
                "complete_text": False,
                "previous_gap": str(last.get("gap") or "")[:220],
            }
            if (
                estimated_input(
                    [
                        {"role": "system", "content": SYSTEM + INSTRUCTION},
                        {"role": "user", "content": encoded(supplemental)},
                    ]
                )
                + 1600
                > cap
            ):
                break
            last = call(
                "verify_conclusion/other_sections", INSTRUCTION, supplemental, 1400
            )
            if not isinstance(last, dict) or not isinstance(
                last.get("citations"), list
            ):
                break
            sent.update(w["id"] for w in batch)
            by_id.update({w["id"]: w for w in batch})
            reviewed = sorted({w["source"] for w in by_id.values()})
            if (
                last.get("stance") == "answered"
                and not missing(last)
                and last["citations"]
            ):
                verdict = last
                break
            if last.get("stance") == "partial" and last["citations"]:
                verdict = last
            if len(sent) == len(all_windows):
                complete = True
                checks["complete_text"] = True
                if (
                    not spec["choices"]
                    and missing(verdict)
                    and last.get("stance") in {"unanswerable", "abstained"}
                ):
                    verdict = {
                        **last,
                        "stance": "unanswerable",
                        "gap": last.get("gap")
                        or "The complete supplied source was reviewed.",
                        "evidence_kind": "gap",
                        "scope_match": True,
                    }
                break
    typed = (
        isinstance(verdict, dict)
        and isinstance(verdict.get("citations"), list)
        and type(verdict.get("scope_match")) is bool
        and type(verdict.get("conflict")) is bool
        and verdict.get("stance")
        in {"answered", "partial", "abstained", "unanswerable"}
    )
    if not typed:
        old = (verdict.get("decision") or {}) if isinstance(verdict, dict) else {}
        label = old.get("choice")
        # Existing numeric clients can prove a scalar by checking its value in a complete literal passage.
        if (
            not spec["relations"]
            and isinstance(label, str)
            and re.fullmatch(r"[0-9.,]+", spec["choices"].get(label, ""))
            and old.get("source") in by_id
            and verdict.get("complete") is True
        ):
            verdict = dict(
                stance=old.get("stance"),
                scope_match=True,
                conflict=False,
                choice=label,
                answer=spec["choices"][label],
                evidence_kind="direct",
                citations=[dict(id=old["source"], quote=old.get("quote"))],
            )
        else:
            from .planner import ModelCallError

            raise ModelCallError(
                "Evidence verdict is missing required typed fields", "schema_error"
            )
    stance = verdict["stance"]
    gap = str(verdict.get("gap") or "").strip()[:700]
    relation = verdict.get("relation")
    letter = verdict.get("choice")
    if spec["relations"]:
        letter = next((k for k, v in spec["relations"].items() if v == relation), None)
    if not isinstance(letter, str):
        letter = None
    short = " ".join(str(verdict.get("answer") or "").split())[:900]
    if (
        not spec["choices"]
        and re.match(
            r"^(?:is|are|do|does|did|can|could|was|were|has|have)\b",
            spec["question"],
            re.I,
        )
        and not re.search(r"if so|and (?:what|how|which|why)", spec["question"], re.I)
    ):
        boolean = re.match(r"^(yes|no)\b", short, re.I)
        if boolean:
            short = boolean[1].capitalize()
    if not spec["choices"] and missing(verdict) and stance == "answered":
        stance = "unanswerable" if finite and complete else "partial"
        verdict["evidence_kind"] = "gap"
        gap = gap or "The requested detail is not reported in the reviewed text."
    if spec["choices"] and letter in spec["choices"]:
        short = spec["choices"][letter]
    checks.update(
        scope_reviewed=verdict["scope_match"],
        relation=relation,
        conditions=str(verdict.get("conditions") or "")[:420],
        evidence_kind=verdict.get("evidence_kind"),
        conflict=verdict["conflict"],
    )
    citations = []
    bad = False
    negative = bool(
        re.search(
            r"(?:which|what).{0,160}\b(?:not|never)\s+(?:produc\w*|detect\w*|observ\w*|report\w*|found|present|listed|used)|\bexcept\b|\babsent\b|未产生|哪.{0,12}(?:未|不)",
            spec["question"],
            re.I,
        )
    )
    for ref in verdict["citations"][:8]:
        if (
            not isinstance(ref, dict)
            or not isinstance(ref.get("id"), str)
            or ref["id"] not in by_id
        ):
            bad = True
            continue
        w = by_id[ref["id"]]
        p = docs[w["source"]]
        text = p["text"]
        span = (
            (0, len(w["text"]))
            if "quote" not in ref and "start" not in ref and "end" not in ref
            else locate(
                w["text"],
                ref.get("quote", ""),
                start=ref.get("start"),
                end=ref.get("end"),
            )
        )
        if not span:
            bad = True
            continue
        a, b = w["start"] + span[0], w["start"] + span[1]
        if (
            a and text[a - 1].isalnum() and text[a].isascii() and text[a].isalnum()
        ) or (
            b < len(text)
            and text[b - 1].isascii()
            and text[b - 1].isalnum()
            and text[b].isalnum()
        ):
            bad = True
            continue
        lo, hi = context_span(text, a, b)
        if "|" in text[a:b] or "\t" in text[a:b]:
            from .source_spans import table_scope

            lo, hi, has_header = table_scope(text, a, b)
            if not has_header or lo < w["start"] or hi > w["end"]:
                bad = True
                continue
        if negative and (
            lo < w["start"]
            or hi > w["end"]
            or verdict.get("evidence_kind")
            not in {"explicit_absence", "exhaustive_list"}
        ):
            bad = True
            continue
        if negative and (
            not re.search(r"[.!?。！？;；]\s*$", text[lo:hi]) and hi == len(text)
        ):
            bad = True
            continue
        if negative:
            context = text[lo:hi]
            if verdict.get("evidence_kind") == "explicit_absence" and not re.search(
                r"\b(?:not|no|never|absent|undetect\w*|except|lack\w*|without|failed)\b|没有|未|无",
                context,
                re.I,
            ):
                bad = True
                continue
            if verdict.get("evidence_kind") == "exhaustive_list" and not re.search(
                r"\b(?:only|all|exclusiv\w*|consist\w*|both|neither)\b|仅|全部|除了",
                context,
                re.I,
            ):
                bad = True
                continue
            a, b = lo, hi
        citation = dict(
            source=p["id"],
            paper_id=p["id"],
            version=p.get("version"),
            start=a,
            end=b,
            quote=text[a:b],
            context_start=lo,
            context_end=hi,
            sha256=p.get("sha256") or hashlib.sha256(text.encode()).hexdigest(),
            url=p.get("url"),
        )
        if register:
            citation.update(register(p, a, b))
        citations.append(citation)
    checks["source_located"] = bool(citations)
    neutral = spec["relations"] and relation == "uncertain"
    gap_answer = (stance == "unanswerable" and not spec["choices"]) or neutral
    unmeasured = verdict.get("evidence_kind") == "explicit_absence" and any(
        re.search(
            r"\b(?:no|without)\b[^.;]{0,80}\b(?:observations?|measurements?|data|evidence|information)\b|\b(?:not|never)\s+(?:measured|studied|evaluated|assessed|examined|reported)\b|未(?:测量|报告|研究)|没有.{0,8}数据",
            docs[c["paper_id"]]["text"][c["context_start"] : c["context_end"]],
            re.I,
        )
        for c in citations
    )
    scope_gap = bool(
        gap_answer
        and finite
        and complete
        and reviewed
        and gap
        and (verdict.get("evidence_kind") in {"gap", "mixed", "direct"} or unmeasured)
    )
    if (
        neutral
        and scope_gap
        and not bad
        and not verdict["conflict"]
        and not verdict.get("failure")
    ):
        stance = "answered"
    valid = bool(
        not bad
        and not verdict["conflict"]
        and (verdict["scope_match"] or scope_gap)
        and (scope_gap if gap_answer else citations)
        and (
            letter in spec["choices"]
            if spec["choices"]
            else short or stance == "unanswerable"
        )
    )
    if valid and spec["choices"] and not spec["relations"] and stance == "answered":
        from .literature_answer import _INSUFFICIENT

        if _INSUFFICIENT.fullmatch(short):
            return finish(
                "abstained", gap=gap or "No decisive support in the reviewed sources."
            )
        try:
            literal = supported_option(short, " ".join(c["quote"] for c in citations))
            if literal:
                checks["literal_check"] = literal["status"]
                if literal.get("requires_review") or literal.get("withhold"):
                    scalar = bool(re.fullmatch(r"[\d.,]+(?:\s*%)?", short))
                    valid = bool(
                        scalar
                        or (
                            verdict["scope_match"]
                            and checks["conditions"]
                            and not checks["conflict"]
                        )
                    )
                    if not valid:
                        gap = "The proposed interpretation lacks a verified comparison or condition."
        except ValueError as err:
            valid = False
            gap = str(err)
    if stance in {"answered", "unanswerable"} and not valid:
        stance = "partial" if selected else "abstained"
    checks["label_supported"] = bool(valid and stance in {"answered", "unanswerable"})
    return finish(
        stance,
        label=letter if valid else None,
        short=short,
        citations=citations,
        gap=gap
        or (
            ""
            if valid
            else "The source, scope or required entailment could not be verified."
        ),
    )
