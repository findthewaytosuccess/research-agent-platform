"""Goal-focused acquisition and literal evidence lookup within the current source scope."""

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

from ..papers import fetch_paper
from ..rag import _tokens
from ..research_runtime import evidence
from ..count_answer import count_question
from ..evidence_grounding import source_sentences


def identity(paper):
    return paper.get("arxiv_id") or paper.get("doi") or paper["id"]


def registered_passages(cards, pool):
    """Expose only already-read quotations whose offsets still match the paper."""
    texts = {p["id"]: p.get("text") or "" for p in pool}
    for pid, card in cards.items():
        text = texts.get(pid, "")
        for fact in card["facts"].values():
            start, end = fact["start"], fact["end"]
            if not (0 <= start < end <= len(text)) or text[start:end] != fact["quote"]:
                continue
            prefix = text[:start]
            yield dict(text=fact["quote"], chunk_id=fact["evidence_id"], title=card["title"],
                       url=card.get("url"), access_level=card.get("access_level"), char_start=start,
                       begins_at_boundary=not prefix.strip() or bool(re.search(r"(?:[.!?。！？]|\n\s*\n)\s*$", prefix)),
                       ends_mid_token=end < len(text) and text[end].isalnum())


def mirror_path(paper,root):
    ar=paper.get("arxiv_id") or ""
    return Path(root)/"public-mirror"/(ar+".json") if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?",ar) else None


def acquire(paper, root, folder, meter, online):
    if paper["access_level"] == "fulltext":
        return "already_readable"
    if not paper.get("public"):
        return "private_no_public_lookup"
    ar = paper.get("arxiv_id") or ""
    mirror = mirror_path(paper,root)
    if mirror and mirror.is_file():
        body = json.loads(mirror.read_bytes())
        if (
            body.get("arxiv_id") != ar
            or body.get("title") != paper["title"]
            or not body.get("pdf_sha256")
        ):
            return "identity_mismatch"
        text = body["text"]
        route = "registered_public_snapshot"
    elif online:
        meter.consume("search_requests")
        subject = dict(paper, abstract=paper.get("text", ""))
        raw = {}
        if ar and re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", ar):
            from ..paper_access import _pdf_result

            try:
                raw = {**_pdf_result(subject, folder), "access_level": "fulltext"}
            except (ValueError, OSError):
                raw = {}
        if not raw:
            raw = fetch_paper(subject, folder)
        if raw.get("acquisition"):
            paper["acquisition"] = raw["acquisition"]
        if raw.get("access_level") != "fulltext":
            attempts = (
                raw.get("acquisition_attempts")
                or raw.get("access_attempts")
                or raw.get("errors")
            )
            return "body_unavailable " + str(attempts or "no_verified_copy")[:220]
        text = raw.get("text") or ""
        route = (raw.get("acquisition") or {}).get("route") or "verified_public_source"
        paper.update({k: raw[k] for k in ("available_tables", "parsed_sections", "parser_version", "table_quality") if k in raw})
    else:
        return "no_readable_version_in_selected_scope"
    if len(text.strip()) < 400:
        return "body_parse_incomplete"
    paper.update(text=text, access_level="fulltext", acquisition_route=route, acquired_text_sha256=hashlib.sha256(text.encode()).hexdigest())
    return route


def passages(text, focus, limit=20, seen=()):
    tokens = set(_tokens(focus))
    spans = []
    # Overlap line windows to preserve extracted PDF coordinates, table headings and units.
    points = [m.start() for m in re.finditer(r"(?m)^", text)]
    if len(points) < 6:
        points = list(range(0, len(text), 180))
    for start in points:
        chunk = text[start : start + 950]
        if any(a <= start < b for a, b in seen):
            continue
        if not chunk.strip():
            continue
        terms = Counter(_tokens(re.sub(r"\[P\d+:L\d+\]", "", chunk)))
        spans.append((start, chunk, terms))
    df = Counter(t for _, _, terms in spans for t in terms if t in tokens)
    rated = []
    for start, chunk, terms in spans:
        score = sum(
            math.log1p(len(spans) / (1 + df[t])) * min(2, terms[t])
            for t in tokens
            if t in terms
        )
        rated.append((-score, start, chunk))
    chosen = []
    for _, start, chunk in sorted(rated):
        if all(abs(start - v[0]) >= 380 for v in chosen):
            chosen.append((start, chunk))
        if len(chosen) == limit:
            break
    return chosen


def read(paper, goal, focus, meter, reg, dest, previous=None):
    meter.consume("papers_to_read")
    seen = (previous or {}).get("inspected", [])
    excerpts = passages(paper["text"], goal + " " + focus, seen=seen)
    text = paper["text"]
    digest = hashlib.sha256(text.encode()).hexdigest()
    card = {
        k: paper.get(k)
        for k in (
            "id",
            "title",
            "doi",
            "arxiv_id",
            "url",
            "ref",
            "access_level",
            "provider",
            "acquisition", "parsed_sections", "available_tables", "table_quality",
            "year",
        )
    }
    card.update(
        sha256=digest,
        coverage=list((previous or {}).get("coverage", [])),
        facts=dict((previous or {}).get("facts", {})),
        unknown=[],
        inspected=seen + [[a, a + len(t)] for a, t in excerpts],
    )
    if not excerpts:
        card["unknown"] = [] if card["facts"] else ["already_inspected_sections" if text and seen else "no_readable_text"]
        return card
    result = meter.call(
        "locate_evidence",
        'Answer ONLY the part of the original question about THIS paper. Match model variant, training stage and units precisely. If irrelevant or insufficient return {"facts":[]}. Otherwise return {"facts":[{"answer":"short factual answer with the precise value and method","excerpt":number,"quote":"literal contiguous substring from that excerpt supporting this value"}]}. Include up to four facts. Never infer a missing number. Preserve page and table labels if crossing lines.',
        dict(
            goal=goal,
            focus=focus,
            title=paper["title"],
            level=paper["access_level"],
            excerpts=[{"id": i, "text": c} for i, (_, c) in enumerate(excerpts)],
        ),
        900,
    )
    count_target = count_question(goal)
    path = dest / (digest + ".txt")
    path.write_bytes(text.encode())
    art = reg.register(
        path, "source-" + hashlib.sha256(paper["id"].encode()).hexdigest()[:24]
    )["record"]["ref"]
    with reg.db(True) as db:
        for fact in result.get("facts", [])[:4]:
            idx = fact.get("excerpt")
            quote = fact.get("quote")
            answer = fact.get("answer")
            if (
                type(idx) != int
                or not 0 <= idx < len(excerpts)
                or not isinstance(quote, str)
                or not 4 <= len(quote) <= 610
                or not isinstance(answer, str)
            ):
                continue
            start, chunk = excerpts[idx]
            pos = chunk.find(quote)
            if pos < 0:
                # PDF line numbers and whitespace can interrupt an otherwise literal quotation.
                tokens = re.findall(r"\S+", re.sub(r"\[P\d+:L\d+\]", "", quote))
                if not tokens:
                    continue
                sep = r"(?:\s|\[P\d+:L\d+\])+"
                match = re.search(sep.join(re.escape(t) for t in tokens), chunk)
                if not match:
                    continue
                pos = match.start()
                quote = match.group()
            offset = start + pos
            if count_target:
                # Bind the receipt to the complete source sentence when the reader selected a fragment.
                # Keep the source wording even when the model attached an unsupported numerical answer.
                left = max(0, offset - 600)
                right = min(len(text), offset + len(quote) + 600)
                window = dict(text=text[left:right], char_start=left,
                              ends_mid_token=right < len(text) and text[right].isalnum())
                for relative, sentence in source_sentences(window, min_length=5):
                    at = left + relative
                    if at <= offset and offset + len(quote) <= at + len(sentence):
                        offset, quote = at, sentence
                        break
                answer = quote
            ev = evidence.register(
                reg,
                db,
                art,
                dict(type="text_span", char_start=offset, char_end=offset + len(quote)),
            )["evidence"]
            card["facts"]["answer" + str(len(card["facts"]) + 1)] = dict(
                value=answer[:600],
                origin="source_explicit",
                evidence_id=ev["evidence_id"],
                artifact_ref=art,
                start=offset,
                end=offset + len(quote),
                quote=quote,
            )
            card["coverage"].append(
                dict(start=offset, end=offset + len(quote), focus=focus)
            )
    if not card["facts"] and len(text)<=500 and paper["access_level"]=="fulltext" and set(_tokens(goal+" "+focus)) & set(_tokens(text)):
        # Preserve the complete primary passage when a short supplied note can be
        # inspected directly. No inferred method or numerical conclusion is added.
        with reg.db(True) as db:
            item=evidence.register(reg,db,art,dict(type="text_span",char_start=0,char_end=len(text)))["evidence"]
        card["facts"]["source_passage"]=dict(value="原文摘录："+text,origin="source_explicit",evidence_id=item["evidence_id"],artifact_ref=art,start=0,end=len(text),quote=text)
        card["coverage"].append(dict(start=0,end=len(text),focus=focus))
    if not card["facts"]:
        card["unknown"] = ["requested_fact_not_located_in_read_sections"]
    return card
