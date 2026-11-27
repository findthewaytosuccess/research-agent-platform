"""Resolve explicit materials through existing source identities, with versioned evidence."""

import hashlib
from pathlib import Path
import re

from ..library import LiteratureLibrary
from ..paper_input import pdf_text
from ..papers import plain_text, same_publication
from ..rag import _tokens, chunk_text
from ..research_runtime import evidence


def resolve(ref, root, profile):
    if ref.startswith("library:"):
        row = LiteratureLibrary(Path(root) / "library.sqlite").get(ref[8:])
        if not row:
            raise ValueError("Unknown library reference")
        if profile == "deepseek" and row.get("public") is not True:
            raise ValueError("Private materials require a local model")
        text = (
            Path(row["local_text_path"]).read_text(encoding="utf-8")
            if row.get("local_text_path")
            else row.get("abstract", "")
        )
        if row.get("content_sha256") and hashlib.sha256(text.encode()).hexdigest() != row["content_sha256"]:
            raise ValueError("Library snapshot changed")
        return {
            k: row.get(k)
            for k in ("id", "title", "doi", "arxiv_id", "year", "url", "public", "access_level", "provider","version","openalex_id","has_content","content_urls")
        } | {"text": text, "ref": ref}
    if profile != "local":
        raise ValueError("Local files require the local model profile")
    path = Path(ref)
    if not path.is_file() or path.stat().st_size > 12 * 1024**2:
        raise ValueError("Invalid material")
    raw = path.read_bytes()
    if path.suffix.lower() == ".pdf":
        text = pdf_text(raw)[0]
    elif path.suffix.lower() in (".html", ".htm"):
        text = plain_text(raw.decode("utf-8"))
    elif path.suffix.lower() in (".txt", ".md"):
        text = raw.decode("utf-8-sig")
    else:
        raise ValueError("Unsupported local material format")
    return dict(
        id="local-" + hashlib.sha256(raw).hexdigest()[:24],
        title=path.stem,
        public=False,
        access_level="fulltext",
        text=text,
        ref=ref,
        url="",
        year=None,
    )


TERMS = "method experiment baseline dataset evaluation metric training inference budget threshold ablation limitation implementation results protocol recall average".split()


def windows(paper, focus, seen=(), count=12):
    text = paper["text"]
    chunks = list(chunk_text(text))
    wanted = set(_tokens(focus))
    # Consider windows throughout the source. Cover multiple regions before taking neighbours.
    options = []
    for chunk in chunks:
        pos = chunk["char_start"]
        for off in range(0, len(chunk["text"]), 560):
            start = pos + off
            end = min(chunk["char_end"], start + 560)
            excerpt = text[start:end]
            if len(excerpt.strip()) < 30 or any(max(start, a) < min(end, b) for a, b in seen):
                continue
            tokens = set(_tokens(excerpt))
            weight = 3 * len(tokens & wanted) + sum(t in tokens for t in TERMS)
            if re.search(r"\b(table|experiment|evaluat|baseline|we use|train|setup|result)", excerpt, re.I):
                weight += 2
            options.append((weight, start, end))
    result = []
    for _, start, end in sorted(options, key=lambda v: (-v[0], v[1])):
        if any(abs(start - r["start"]) < 450 for r in result):
            continue
        result.append(dict(id="p" + str(start), start=start, end=end, text=text[start:end]))
        if len(result) >= count:
            break
    return result


def paper_priority(paper, query):
    terms = set(_tokens(query))
    return (
        len(terms & set(_tokens(paper["title"]))) * 3
        + len(terms & set(_tokens(paper["text"][:3000])))
        + (4 if paper.get("access_level") == "fulltext" else 0)
    )


FIELDS = (
    "problem",
    "mechanism",
    "assumptions",
    "formula",
    "data_split",
    "metric_definition",
    "baselines",
    "resources",
    "results",
    "author_limitations",
    "inferred_limitations",
    "relevance",
)


def read_card(paper, focus, meter, reg, folder, previous=None):
    digest = hashlib.sha256(paper["text"].encode()).hexdigest()
    seen = previous["coverage"] if previous and previous["sha256"] == digest else []
    passages = windows(paper, focus, [(r["start"], r["end"]) for r in seen])
    public = {
        k: paper.get(k)
        for k in ("id", "title", "doi", "arxiv_id", "year", "url", "access_level", "provider", "ref")
    }
    card = {
        **public,
        "sha256": digest,
        "coverage": list(seen),
        "facts": dict(previous["facts"]) if seen else {},
        "extraction_limit": "Extracted text only; equations, table columns and reading order may require visual inspection.",
    }
    if paper.get("access_level") == "metadata" or not passages:
        card["unknown"] = [f for f in FIELDS if f not in card["facts"]]
        return card
    meter.consume("papers_to_read")
    reply = meter.call(
        "read_sections",
        "Read for the stated focus. Return JSON {facts:[{field,value,pid,origin}]}. Use each applicable field once, omit unknowns. pid identifies the supplied excerpt supporting that specific value. origin=source_explicit or analyst_inference. Separate author_limitations from inferred_limitations. Preserve exact numeric conditions. Write concise Chinese except formulas/technical names. Field vocabulary: "
        + ", ".join(FIELDS),
        dict(
            title=paper["title"],
            focus=focus,
            evidence_level=paper["access_level"],
            passages=[{"pid": v["id"], "text": v["text"]} for v in passages],
        ),
        2100,
    )
    candidates = {p["id"]: p for p in passages}
    path = folder / (digest + ".txt")
    if not path.exists():
        path.write_bytes(paper["text"].encode())
    art = reg.register(path, "doc-" + hashlib.sha256(paper["id"].encode()).hexdigest()[:24])["record"]["ref"]
    rows = reply.get("facts")
    if not isinstance(rows, list):
        raise ValueError("Invalid paper card")
    with reg.db(True) as db:
        for fact in rows:
            if (
                not isinstance(fact, dict)
                or fact.get("field") not in FIELDS
                or fact.get("pid") not in candidates
                or fact.get("origin") not in ("source_explicit", "analyst_inference")
                or not isinstance(fact.get("value"), str)
            ):
                continue
            p = candidates[fact["pid"]]
            ev = evidence.register(
                reg, db, art, dict(type="text_span", char_start=p["start"], char_end=p["end"])
            )["evidence"]
            card["facts"][fact["field"]] = {
                "value": fact["value"][:900],
                "origin": fact["origin"],
                "evidence_id": ev["evidence_id"],
                "artifact_ref": art,
                "start": p["start"],
                "end": p["end"],
                "quote": ev["selected_value"],
            }
    task_key = hashlib.sha256((digest + "\0" + focus).encode()).hexdigest()
    card["coverage"].extend(
        {"start": p["start"], "end": p["end"], "focus": focus, "reading_key": task_key} for p in passages
    )
    card["unknown"] = [f for f in FIELDS if f not in card["facts"]]
    return card


def cited(seed, pool, forward=False):
    def mentions(body, target):
        body = re.sub(r"\[P\d+:L\d+\]\s*", "", body)
        headings = list(re.finditer(r"(?im)^\s*(?:\d+\.?\s+)?(?:references|bibliography|参考文献)\s*$", body))
        if not headings:
            return False
        references = " ".join(body[headings[-1].end() :].casefold().split())
        identifiers = [target.get("doi"), target.get("arxiv_id"), target.get("title")]
        return any(x and len(x) >= 6 and " ".join(x.casefold().split()) in references for x in identifiers)

    return [
        d
        for d in pool
        if d["id"] != seed["id"]
        and not same_publication(d, seed)
        and (mentions(d["text"], seed) if forward else mentions(seed["text"], d))
    ]


def discover(query, meter, remaining, store, *, probe_topic=None):
    from ..papers import _search_one, screen_discovery, _fetch_provider_paper, acquisition_leads
    from ..paper_access import _verified_provider_result

    found = []
    status = []
    from ..provider_health import gateway,scope,measured
    if getattr(meter,"search_rounds",0)>=meter.limit.get("query_rounds",60):
        from .model import BudgetError
        raise BudgetError("query_rounds")
    gates=gateway(_search_one)
    meter.search_rounds=getattr(meter,"search_rounds",0)+1
    names=["crossref","europepmc","arxiv","openalex"]
    if re.search(r"algorithm|language model|transformer|physics|molecular dynamics|computational",query,re.I):
        names=["arxiv","openalex","crossref","europepmc"]
    if re.search(r"clinical|patients?|medical|cells?|cortex|cancer",query,re.I):
        names=["europepmc","openalex","crossref","arxiv"]
    remaining_budget=meter.limit["search_requests"]-meter.searches
    # Reserve one alternative provider query on the first search when possible.
    allowance=max(1,remaining_budget-1) if meter.search_rounds==1 else remaining_budget
    start=meter.searches
    events=[]
    for provider in gates.rank(names):
        if meter.searches-start>=allowance or meter.searches>=meter.limit["search_requests"] or meter.remaining()<1:break
        def sent():
            meter.consume("search_requests")
            meter.discovery_requests=getattr(meter,"discovery_requests",0)+1
        before=meter.searches
        try:
            with measured(meter):
                batch,origin=gates.query(provider,query,min(24,remaining*3),_search_one,scope=scope(),before_send=sent,timeout=min(25,meter.remaining()))
            found+=batch;status.append([provider,len(batch)])
            events.append(dict(provider=provider,status="ok" if batch else "no_results",route=origin,sent=meter.searches-before,count=len(batch)))
        except (ValueError,OSError) as err:
            reason=getattr(err,"status","unavailable");status.append([provider,reason])
            events.append(dict(provider=provider,status=reason,sent=meter.searches-before,retry_after=getattr(err,"retry_after",None)))
    if hasattr(meter,"provider_events"):meter.provider_events.extend(events)
    docs = []
    from .model import save
    selected, screening = screen_discovery(found, query)
    receipt = dict(query=query,query_round=meter.search_rounds,provider_events=events,provider_responses=status,raw_results=len(found),eligible=len(selected),
                   excluded=screening.get("excluded",[])[:12],access_attempts=[])
    if probe_topic and len(selected)<remaining:
        leads=acquisition_leads(found,selected,probe_topic,min(2,remaining-len(selected)))
        selected.extend(leads)
        receipt["provisional_ids"]=[p["id"] for p in leads]
    for d in selected[:remaining]:
        body = d.get("abstract") or ""
        level = "abstract" if body else "metadata"
        if (
            d["provider"] in ("arxiv", "europepmc")
            and meter.remaining() >= 25
            and getattr(meter,"fulltext_attempts",0)<meter.limit.get("fulltext_acquisitions",60)
            and meter.searches < meter.limit["search_requests"]-(1 if meter.search_rounds==1 else 0)
        ):
            meter.consume("search_requests")
            meter.fulltext_attempts=getattr(meter,"fulltext_attempts",0)+1
            try:
                with measured(meter):native = _fetch_provider_paper(d, store)
                if _verified_provider_result(native, d):
                    body = native["text"]
                    level = "fulltext"
            except (ValueError, OSError) as exc:
                receipt["access_attempts"].append(dict(id=d["id"],status=getattr(exc,"status",type(exc).__name__)))
        docs.append({**d, "text": body, "access_level": level, "public": True})
    receipt["returned"]=[{"id":p["id"],"access_level":p["access_level"]} for p in docs]
    save(Path(store)/"paper-discovery.json",receipt)
    return docs, status


def online_citations(seed, direction, meter):
    """Count every OpenAlex call; materialize only verified work identities."""
    from ..scholarly_sources import (
        _request_json,
        _abstract,
        _openalex_locations,
        _normalized_doi,
        SourceError,
    )
    from ..papers import _paper

    ident = seed.get("openalex_id") or ""
    doi = _normalized_doi(seed.get("doi"))
    work_id = ident.rsplit("/", 1)[-1]
    if not re.fullmatch(r"W[0-9]+", work_id) and not doi:
        return [], "missing DOI/OpenAlex ID"

    def lookup(path, params=None):
        if meter.remaining() < 16 or meter.searches >= meter.limit["search_requests"]:
            return {}
        meter.consume("search_requests")
        return _request_json("openalex", path, params)

    try:
        from urllib.parse import quote

        seed_row = lookup(
            "/works/" + (work_id if re.fullmatch(r"W[0-9]+", work_id) else "doi:" + quote(doi, safe="/"))
        )
        if not seed_row:
            return [], "citation budget exhausted"
        if doi and _normalized_doi(seed_row.get("doi")) != doi:
            return [], "seed identity mismatch"
        actual = seed_row.get("id", "").rsplit("/", 1)[-1]
        if not re.fullmatch(r"W[0-9]+", actual):
            return [], "invalid seed record"
        if direction == "forward":
            batch = lookup("/works", {"filter": "cites:" + actual, "per_page": 2}).get("results", [])
            batch = [w for w in batch if seed_row["id"] in w.get("referenced_works", [])]
        else:
            batch = []
            for link in seed_row.get("referenced_works", [])[:2]:
                if isinstance(link, str) and re.fullmatch(r"https://openalex.org/W[0-9]+", link):
                    w = lookup("/works/" + link.rsplit("/", 1)[-1])
                    if w.get("id") == link:
                        batch.append(w)
        result = []
        for w in batch:
            title = w.get("title")
            abstract = _abstract(w.get("abstract_inverted_index"))
            if not title:
                continue
            wdoi = _normalized_doi(w.get("doi"))
            p = _paper(
                "openalex",
                title,
                [],
                w.get("publication_year"),
                wdoi,
                w.get("id"),
                abstract,
                openalex_id=w.get("id"),
                oa_locations=_openalex_locations(w),
            )
            result.append(
                {
                    **p,
                    "text": abstract,
                    "access_level": "abstract" if abstract else "metadata",
                    "public": True,
                }
            )
        return result, "verified OpenAlex citation edges" if result else "no confirmed edges within budget"
    except SourceError as exc:
        return [], exc.status
