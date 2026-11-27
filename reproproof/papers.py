"""Bounded public-paper discovery and acquisition, with explicit evidence levels.

Only reviewed public API domains are fetched. Optional source credentials stay
in their own API adapter. Publisher and institutional links are manual handoffs.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
import threading
import time
import unicodedata
from urllib import error, parse, request
import xml.etree.ElementTree as ET

MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = 20
PROVIDERS = ("europepmc", "arxiv", "crossref", "openalex")
PMC_ROOT = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
_arxiv_lock = threading.Lock()
_last_arxiv = 0.0


class PaperError(ValueError):
    def __init__(self, message, status="access_failed", http_status=None):
        super().__init__(message)
        self.status = status
        self.http_status = http_status


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate_url(url):
    parsed = parse.urlsplit(url)
    paths = {"www.ebi.ac.uk": "/europepmc/webservices/rest/",
             "export.arxiv.org": "/api/query", "arxiv.org": "/html/",
             "api.crossref.org": "/works"}
    if (parsed.scheme != "https" or parsed.hostname not in paths or parsed.username
            or parsed.password or parsed.port not in {None, 443} or parsed.fragment
            or not parsed.path.startswith(paths.get(parsed.hostname, "\x00"))):
        raise PaperError("Only reviewed HTTPS scholarly endpoints are permitted")
    return parsed


def _read_body(response, budget):
    length = response.headers.get("Content-Length")
    if length is not None:
        try:
            length = int(length)
        except (TypeError, ValueError):
            raise PaperError("Invalid response length", "invalid_response") from None
        if length < 0:
            raise PaperError("Invalid response length", "invalid_response")
        if length > budget:
            raise PaperError("Response exceeds the acquisition budget", "response_too_large")
    body = response.read(budget + 1)
    if len(body) > budget:
        raise PaperError("Response exceeds the acquisition budget", "response_too_large")
    if length is not None and len(body) != length:
        raise PaperError("Incomplete source response", "connection_error")
    return body


def _read_url(url):
    parsed = _validate_url(url)
    global _last_arxiv
    if parsed.hostname == "export.arxiv.org":
        # arXiv API asks clients to space repeated requests by at least 3 seconds.
        with _arxiv_lock:
            delay = 3 - (time.monotonic() - _last_arxiv)
            if delay > 0:
                time.sleep(delay)
            _last_arxiv = time.monotonic()
    req = request.Request(url, headers={"User-Agent": "ReproProof-public-research/0.3",
                                      "Accept-Encoding": "identity",
                                      "Accept": "application/json, application/xml, text/html"})
    try:
        from .provider_health import outbound
        outbound()
        with request.build_opener(NoRedirect).open(req, timeout=TIMEOUT) as response:
            return _read_body(response, MAX_BYTES)
    except error.HTTPError as exc:
        code = exc.code
        exc.close()
        status = {401: "auth_required", 403: "access_denied", 404: "not_found", 429: "rate_limited"}.get(code, "access_failed")
        from .provider_health import retry_seconds
        failure=PaperError(f"Public source returned HTTP {code}; no redirect or login followed", status, code)
        failure.retry_after=retry_seconds(exc.headers.get("Retry-After") if exc.headers else None)
        raise failure from None
    except (OSError, HTTPException):
        raise PaperError("Public source connection failed or timed out", "connection_error") from None


def _clean(value):
    return " ".join(str(value or "").split())


class _PlainHTML(HTMLParser):
    def __init__(self, article_only=False):
        super().__init__(convert_charrefs=True)
        self.article_only, self.in_article, self.skip = article_only, 0, 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "article":
            self.in_article += 1
        if tag in {"script", "style", "nav"}:
            self.skip += 1
        if tag in {"p", "div", "section", "h1", "h2", "h3", "li", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "nav"}:
            self.skip = max(0, self.skip - 1)
        if tag == "article":
            self.in_article = max(0, self.in_article - 1)
        if tag in {"p", "div", "section", "h1", "h2", "h3", "li"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip and (not self.article_only or self.in_article):
            self.parts.append(data)

    def text(self):
        return "\n".join(_clean(line) for line in "".join(self.parts).splitlines() if line.strip())


def plain_text(value):
    parser = _PlainHTML()
    parser.feed(str(value or ""))
    return parser.text()


def _xml(raw):
    # ElementTree does not retrieve external DTDs. Reject any internal subset or
    # entity declaration before parsing, including entity expansion attacks.
    if len(raw) > MAX_BYTES or b"\x00" in raw or re.search(br"<!ENTITY|<!DOCTYPE[^>]*\[", raw, re.I):
        raise PaperError("Entity declarations/internal DTDs or oversized XML are not allowed")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise PaperError("Invalid scholarly XML: " + str(exc), "invalid_response") from None


def _doi(value):
    value = _clean(value).lower()
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value)
    return value if re.fullmatch(r"10\.[0-9]{4,9}/\S+", value) else None


def _paper(provider, title, authors, year, doi, url, abstract, **extra):
    title, abstract, doi = plain_text(title), plain_text(abstract), _doi(doi)
    stable = doi or extra.get("arxiv_id") or extra.get("pmcid") or url or title
    return {"id": "paper-" + hashlib.sha256(str(stable).encode()).hexdigest()[:24],
            "title": title, "authors": [_clean(a) for a in authors if _clean(a)],
            "year": int(year) if str(year).isdigit() else None,
            "doi": doi, "url": url, "provider": provider, "abstract": abstract,
            "fulltext_url": None, "access_level": "abstract" if abstract else "metadata",
            "license": None, "public": True, **extra}


def _list_field(record, key):
    values = record.get(key) if isinstance(record, dict) else None
    return values if isinstance(values, list) else []


def parse_europepmc(data):
    results = []
    group = data.get("resultList") if isinstance(data, dict) else None
    items = group.get("result") if isinstance(group, dict) else None
    if not isinstance(items, list):
        raise PaperError("Europe PMC response lacks resultList.result", "invalid_response")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not item["title"].strip():
            continue
        pmcid = item.get("pmcid")
        pmcid = pmcid if isinstance(pmcid, str) and re.fullmatch(r"PMC\d+", pmcid) else None
        oa = item.get("isOpenAccess") == "Y"
        authors = [a.get("fullName", "") for a in _list_field(item.get("authorList"), "author") if isinstance(a, dict)]
        doi = _doi(item.get("doi"))
        url = "https://doi.org/" + parse.quote(doi, safe="/") if doi else "https://europepmc.org/article/" + parse.quote(str(item.get("source", "MED")), safe="") + "/" + parse.quote(str(item.get("id", "")), safe="")
        results.append(_paper("europepmc", item["title"], authors, item.get("pubYear"), doi, url,
            item.get("abstractText", ""), pmcid=pmcid, is_open_access=oa,
            fulltext_url=PMC_ROOT + pmcid + "/fullTextXML" if oa and pmcid else None))
    return results


def parse_arxiv(raw):
    ns = {"a": "http://www.w3.org/2005/Atom", "ar": "http://arxiv.org/schemas/atom"}
    feed = _xml(raw)
    if feed.tag != "{http://www.w3.org/2005/Atom}feed":
        raise PaperError("arXiv response lacks an Atom feed", "invalid_response")
    results = []
    for entry in feed.findall("a:entry", ns):
        entry_id = entry.findtext("a:id", "", ns)
        if entry_id.startswith(("http://arxiv.org/api/errors", "https://arxiv.org/api/errors")):
            raise PaperError("arXiv returned an API error entry", "source_unavailable")
        identifier = entry_id.split("/abs/")[-1]
        if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", identifier):
            continue
        title = entry.findtext("a:title", "", ns)
        if not title.strip():
            continue
        published = entry.findtext("a:published", "", ns)
        results.append(_paper("arxiv", title,
            [a.findtext("a:name", "", ns) for a in entry.findall("a:author", ns)],
            published[:4], entry.findtext("ar:doi", "", ns),
            "https://arxiv.org/abs/" + identifier, entry.findtext("a:summary", "", ns),
            arxiv_id=identifier, is_open_access=True,
            fulltext_url="https://arxiv.org/html/" + identifier))
    return results


def parse_crossref(data, *, for_discovery=False):
    from .paper_access import _repository_location
    message = data.get("message") if isinstance(data, dict) else None
    items = message.get("items") if isinstance(message, dict) else None
    if not isinstance(items, list):
        raise PaperError("Crossref response lacks message.items", "invalid_response")
    results = []
    for item in items:
        if not isinstance(item, dict) or (for_discovery and item.get("type") == "component"):
            continue
        title = next((t for t in _list_field(item, "title") if isinstance(t, str) and t.strip()), None)
        doi = _doi(item.get("DOI"))
        if not title or not doi:
            continue
        dates = _list_field(item.get("published"), "date-parts")
        year = dates[0][0] if dates and isinstance(dates[0], list) and dates[0] else None
        authors = [" ".join(str(a.get(k) or "") for k in ("given", "family")) for a in _list_field(item, "author") if isinstance(a, dict)]
        license_url = next((entry["URL"] for entry in _list_field(item, "license")
                            if isinstance(entry, dict) and isinstance(entry.get("URL"), str)), None)
        paper = _paper("crossref", title, authors, year, doi, "https://doi.org/" + parse.quote(doi, safe="/"),
            item.get("abstract", ""), license=license_url)
        # A Crossref link may also describe a subscription or a text-mining
        # licence. Only carry recognized public-repository copies into retrieval.
        resource = item.get("resource") or {}
        primary = resource.get("primary") if isinstance(resource, dict) else None
        links = item.get("link")
        candidates = [primary.get("URL")] if isinstance(primary, dict) else []
        if isinstance(links, list):
            candidates.extend(link.get("URL") for link in links[:20] if isinstance(link, dict))
        locations = []
        for url in candidates:
            repository = _repository_location(url)
            if repository and repository[0] in {"acl", "pmlr", "zenodo"} and repository[1] not in locations:
                locations.append(repository[1])
        if locations:
            paper["oa_locations"] = [{"url": url, "provider": "crossref", "format": "pdf"} for url in locations]
        results.append(paper)
    return results


def _terms(text):
    stop = {"the", "and", "for", "with", "of", "in", "on", "a", "an", "review", "papers", "literature"}
    words = set(re.findall(r"[a-z0-9]+", text.lower())) - stop
    for part in re.findall(r"[\u3400-\u9fff]+", text):
        words.update(part[i:i + 2] for i in range(max(1, len(part) - 1)))
    return words


def _publication_identifiers(paper):
    """Stable scholarly identifiers only. Version suffixes identify manifestations."""
    result = set()
    doi = _doi(re.sub(r"^doi:\s*", "", str(paper.get("doi") or paper.get("url") or ""), flags=re.I))
    # arXiv DOI version suffixes, like arxiv_id suffixes, identify copies of
    # the same base publication rather than conflicting publication IDs.
    if doi and re.fullmatch(r"10\.48550/arxiv\.(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?", doi):
        doi = re.sub(r"v\d+$", "", doi)
    if doi:
        result.add(("doi", doi))
    arxiv = _clean(paper.get("arxiv_id")).lower()
    if not arxiv:
        match = re.fullmatch(r"https?://(?:www\.)?arxiv\.org/(?:abs|pdf|html)/([^?#]+)", str(paper.get("url") or ""), re.I)
        arxiv = match.group(1).lower() if match else ""
    if not arxiv and doi and doi.startswith("10.48550/arxiv."):
        arxiv = doi.removeprefix("10.48550/arxiv.")
    arxiv = re.sub(r"^(?:arxiv:|https?://(?:www\.)?arxiv\.org/(?:abs|pdf|html)/)", "", arxiv).removesuffix(".pdf")
    if re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?", arxiv):
        result.add(("arxiv", re.sub(r"v\d+$", "", arxiv)))
    pmcid = _clean(paper.get("pmcid")).upper()
    if re.fullmatch(r"PMC\d+", pmcid):
        result.add(("pmcid", pmcid))
    external = re.fullmatch(r"https?://europepmc\.org/article/([A-Z]+)/([A-Za-z0-9._-]+)",
                            str(paper.get("url") or ""), re.I)
    if external:
        result.add(("europepmc", external.group(1).upper() + "/" + external.group(2)))
    return result


def _normalized_words(value):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", _clean(value)).casefold())


def _same_author(left, right):
    a, b = _normalized_words(left), _normalized_words(right)
    if not a or not b:
        return False
    if a == b or a == b[::-1]:
        return True
    # Some providers supply "Smith J", others "Jane Smith". Do not conflate
    # two fully spelled given names just because they start with the same letter.
    return (len(a) == len(b) == 2
            and any(x[0] == y[0] and x[1][0] == y[1][0] and min(len(x[1]), len(y[1])) == 1
                    for x in (a, a[::-1]) for y in (b, b[::-1])))


def _matching_metadata(left, right):
    title = _normalized_words(left.get("title"))
    if not title or title != _normalized_words(right.get("title")):
        return False
    years = (left.get("year"), right.get("year"))
    if not all(str(year).isdigit() and len(str(year)) == 4 for year in years):
        return False
    # Journal publication may follow the preprint by one calendar year.
    preprint = any(kind == "arxiv" for p in (left, right) for kind, _ in _publication_identifiers(p))
    if abs(int(years[0]) - int(years[1])) > int(preprint):
        return False
    a, b = left.get("authors"), right.get("authors")
    return (isinstance(a, list) and isinstance(b, list) and bool(a) and len(a) == len(b)
            and all(_same_author(x, y) for x, y in zip(a, b)))


def _conflicting_ids(left, right):
    for kind in ("doi", "arxiv", "pmcid"):
        first = {v for k, v in left if k == kind}
        second = {v for k, v in right if k == kind}
        if first and second and first.isdisjoint(second):
            return True
    return False


def same_publication(left, right):
    """Positive identity evidence. False also covers unresolved metadata."""
    first, second = _publication_identifiers(left), _publication_identifiers(right)
    return not _conflicting_ids(first, second) and (bool(first & second) or _matching_metadata(left, right))


def _components(items, related):
    """Connected components preserve the provider order for ranking ties."""
    remaining = list(items)
    components = []
    while remaining:
        group = [remaining.pop(0)]
        for member in group:
            linked = [item for item in remaining if related(member, item)]
            if linked:
                group.extend(linked)
                remaining = [item for item in remaining if item not in linked]
        components.append(group)
    return components


def deduplicate(papers, query=""):
    papers = list(papers)
    ids = [_publication_identifiers(p) for p in papers]
    # A shared identifier cannot overrule another conflicting identifier.
    # Check the whole component: pairwise-compatible bridges can still connect
    # contradictory endpoints. Keep every source in that ambiguous component
    # independent, including during the later metadata-only matching phase.
    hard_groups, conflicted = [], set()
    for group in _components(range(len(papers)), lambda i, j: bool(ids[i] & ids[j])):
        if any(_conflicting_ids(ids[i], ids[j]) for n, i in enumerate(group) for j in group[n + 1:]):
            conflicted.update(group)
            hard_groups.extend([i] for i in sorted(group))
        else:
            hard_groups.append(group)
    group_ids = [set().union(*(ids[i] for i in g)) for g in hard_groups]

    def compatible(i, j):
        return (not any(k in conflicted for k in hard_groups[i] + hard_groups[j])
                and not _conflicting_ids(group_ids[i], group_ids[j]) and any(
            _matching_metadata(papers[a], papers[b]) for a in hard_groups[i] for b in hard_groups[j]))

    clusters = []
    for component in _components(range(len(hard_groups)), compatible):
        # If an identifier-less item can match two conflicting DOIs, keep all
        # three records for review instead of attaching it to the first result.
        if all(compatible(i, j) for index, i in enumerate(component) for j in component[index+1:]):
            clusters.append([k for i in component for k in hard_groups[i]])
        else:
            clusters.extend(hard_groups[i] for i in component)

    def availability(p):
        match = re.search(r"v(\d+)$", str(p.get("arxiv_id") or ""), re.I)
        return (p.get("access_level") == "fulltext", bool(p.get("fulltext_url")), bool(p.get("abstract")),
                int(match.group(1)) if match else 0)

    unique = []
    for cluster in clusters:
        records = [papers[i] for i in sorted(cluster)]
        chosen = dict(max(records, key=availability))
        if cluster[0] in conflicted:
            # DOI-derived source IDs may collide for these independent records.
            # Bind the candidate ID to its complete source identity so Agent/RAG
            # dictionaries cannot silently discard another conflicting source.
            source = {k: chosen.get(k) for k in ("id", "provider", "doi", "arxiv_id", "pmcid", "url", "year")}
            identity = json.dumps([{k: v for k, v in source.items() if k != "id"},
                                   sorted(ids[cluster[0]])], sort_keys=True)
            chosen["id"] = "paper-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
            chosen["identity_conflict"] = True
            chosen["provenance"] = list(chosen.get("provenance") or [])
            if source["id"] != chosen["id"] and source not in chosen["provenance"]:
                chosen["provenance"].append(source)
        if len(records) > 1:
            dois = {value for i in cluster for kind, value in ids[i] if kind == "doi"}
            if not chosen.get("doi") and len(dois) == 1:
                chosen["doi"] = next(iter(dois))
            chosen["provenance"] = [{k: p.get(k) for k in ("id", "provider", "doi", "arxiv_id", "pmcid", "url", "year")}
                                    for p in records]
        # Preserve alternate OA links when another source wins the display record.
        # Links do not upgrade the actual evidence level.
        locations = {}
        for record in records:
            for location in record.get("oa_locations", []):
                if isinstance(location, dict) and isinstance(location.get("url"), str):
                    locations.setdefault(location["url"], location)
        if locations:
            chosen["oa_locations"] = list(locations.values())[:20]
        unique.append(chosen)

    wanted = _terms(query)
    query_title = _normalized_words(query)
    # Multiple works with the same title are common for broad topic queries.
    # Give an exact-title boost only when it identifies one candidate.
    matches = [p for p in unique if query_title and _normalized_words(p["title"]) == query_title]
    exact_match = matches[0] if len(matches) == 1 else None
    def score(paper):
        title = len(wanted & _terms(paper["title"]))
        body = len(wanted & _terms(paper.get("abstract", "")))
        return (paper is exact_match, title * 3 + body, bool(paper.get("abstract")), bool(paper.get("fulltext_url")))
    return sorted(unique, key=score, reverse=True)


def _topic_terms(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    terms = _terms(text)
    # Keep other scripts too, e.g. Greek symbols or Cyrillic author names.
    for word in re.findall(r"[^\W_]+", re.sub(r"[\u3400-\u9fff]", " ", text)):
        if not word.isascii():
            terms.add(word)
    common = {"a", "an", "and", "the", "for", "with", "of", "in", "on", "from", "by", "to",
              "at", "using", "as", "or", "is", "are", "study", "studies", "research", "results",
              "method", "methods", "analysis", "review", "paper", "papers", "literature"}
    core = terms - common
    return {_singular(t) for t in core or terms}


def _singular(word):
    if len(word) > 4 and word.isascii():
        if word.endswith("ies"):
            return word[:-3] + "y"
        if word.endswith("s") and not word.endswith(("ss", "us", "is")):
            return word[:-1]
    return word


def screen_discovery(papers, topic):
    """Check public search hits against the topic before fetching bodies or indexing.

    For short keyword queries require all meaningful terms; longer queries can match
    on two thirds. This is a lexical eligibility check, not a scientific verdict.
    Explicitly selected papers and user-provided sources do not go through this path.
    """
    wanted = _topic_terms(topic)
    required = len(wanted) if len(wanted) <= 4 else (2 * len(wanted) + 2) // 3
    accepted, excluded = [], []
    identifier = _doi(topic) or topic.strip().casefold()
    for paper in deduplicate(papers, topic):
        terms = _topic_terms(paper.get("title", "") + " " + (paper.get("abstract") or ""))
        # Scale-prefixed members (e.g. nanocomposites) can satisfy their broader
        # class. A narrower query still requires the scale-specific term.
        terms.update(m[1] for word in tuple(terms) if (m := re.fullmatch(r"(?:nano|micro|macro)([a-z]{4,})", word)))
        matched = wanted & terms
        identifiers = {value.casefold() for value in (paper.get("doi"), paper.get("arxiv_id"),
                                                       paper.get("pmcid"), paper.get("url")) if value}
        if identifier in identifiers or (matched and len(matched) >= required):
            accepted.append(paper)
        else:
            excluded.append({"id": paper["id"], "title": paper["title"], "matched_terms": sorted(matched)})
    return accepted, {"topic": topic, "terms": sorted(wanted), "required_matches": required,
                      "eligible": len(accepted), "excluded": excluded}


def _search_one(provider, query, limit):
    if provider == "europepmc":
        url = PMC_ROOT + "search?" + parse.urlencode({"query": query, "format": "json", "resultType": "core", "pageSize": limit})
        papers = parse_europepmc(json.loads(_read_url(url)))
    elif provider == "arxiv":
        # Quote individual terms to prevent model-generated provider operators.
        terms = re.findall(r"[\w-]+", query, re.UNICODE)
        q = " AND ".join('all:"' + word + '"' for word in terms[:20])
        url = "https://export.arxiv.org/api/query?" + parse.urlencode({"search_query": q, "start": 0, "max_results": limit, "sortBy": "relevance"})
        papers = parse_arxiv(_read_url(url))
    elif provider == "crossref":
        # Supplementary files can precede their parent article in the API ranking.
        url = "https://api.crossref.org/works?" + parse.urlencode({"query.bibliographic": query, "rows": limit + 3})
        papers = parse_crossref(json.loads(_read_url(url)), for_discovery=True)
    elif provider == "openalex":
        from .scholarly_sources import search_openalex
        return search_openalex(query, limit)
    else:
        raise PaperError("Unknown scholarly source", "invalid_request")
    for paper in papers:
        paper["discovery_url"] = url
        paper["retrieved_at"] = datetime.now(timezone.utc).isoformat()
    return papers


def acquisition_leads(raw, accepted, subject, limit=2):
    """Near matches may be fetched for a specific question. Metadata alone cannot answer it."""
    from collections import Counter
    import math
    ignored=set("answer paper research study result question which following effect affect use found range approximately average speed percent percentage contained initially implement implementing how what when many value large strongest change common scientific literature physical".split())
    wanted={w for w in _topic_terms(subject)-ignored if len(w)>2}
    docs=deduplicate(raw,subject)
    known={p["id"] for p in accepted}
    titles=[_topic_terms(p["title"]) for p in docs]
    frequency=Counter(w for words in titles for w in words)
    scored=[]
    for p,title in zip(docs,titles):
        matches=title & wanted
        if p["id"] in known or not matches:continue
        if len(matches)<2 and not any(len(w)>=5 and frequency[w]<=max(2,len(docs)//8) for w in matches):continue
        score=sum(math.log1p(len(docs)/frequency[w]) for w in matches)
        scored.append((score,p))
    return [{**p,"discovery_stage":"provisional","topic_title_matches":sorted(wanted & _topic_terms(p["title"]))}
            for _,p in sorted(scored,key=lambda pair:(-pair[0],pair[1]["id"]))[:limit]]


def discover_papers(query: str, limit: int = 5, providers: tuple = PROVIDERS, *, topic=None, probe_topic=None) -> dict:
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 600:
        raise PaperError("query must contain 1–600 characters")
    if type(limit) is not int or not 1 <= limit <= 12:
        raise PaperError("limit must be an integer in [1,12]")
    if (not isinstance(providers, (tuple, list)) or not providers
            or any(p not in PROVIDERS for p in providers) or len(set(providers)) != len(providers)):
        raise PaperError("providers must be unique reviewed source names")
    papers, errors, outcomes = [], [], []
    depth=min(24,limit*3) if probe_topic else limit
    attempts = dict.fromkeys(providers, 0)

    from .provider_health import gateway,scope
    gates=gateway(_search_one);audience=scope()
    def search(name):
        def sent():attempts[name]+=1
        def query_once():return gates.query(name,query.strip(),depth,_search_one,scope=audience,before_send=sent)[0]
        try:return query_once()
        except ValueError as exc:
            if getattr(exc,"status",None)!="connection_error" or not getattr(exc,"sent",True):raise
        return query_once()

    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        pending = [(name, pool.submit(search, name)) for name in providers]
        for name, future in pending:
            try:
                rows = future.result()
                papers.extend(rows)
                outcomes.append({"provider": name, "status": "ok" if rows else "no_results", "count": len(rows), "attempts": attempts[name]})
            except (ValueError, TypeError, OSError, KeyError) as exc:
                status = getattr(exc, "status", "source_unavailable")
                detail = {"provider": name, "status": status, "error": f"{type(exc).__name__}: {exc}"}
                if getattr(exc, "http_status", None) is not None:
                    detail["http_status"] = exc.http_status
                if getattr(exc,"retry_after",None) is not None:detail["retry_after"]=exc.retry_after
                errors.append(detail)
                outcomes.append({"provider": name, "status": status, "count": 0, "attempts": attempts[name],"retry_after":getattr(exc,"retry_after",None)})
    selected, relevance = screen_discovery(papers, topic or query)
    if probe_topic and len(selected)<limit:
        leads=acquisition_leads(papers,selected,probe_topic,min(2,limit-len(selected)))
        selected.extend(leads)
        relevance.update(raw_results=len(papers),provisional_ids=[p["id"] for p in leads])
    if errors:
        status = "failed" if len(errors) == len(providers) else "partial"
    else:
        status = "ok" if selected else "no_results"
    return {"papers": selected[:limit], "relevance": relevance, "errors": errors,
            "status": status, "providers": outcomes,
            "requests": sum(attempts.values()), "query": query.strip(),
            "note": "Search coverage is limited to the selected public databases; retrieval is not a systematic-review completeness guarantee."}


def _pmc_text(raw):
    article = _xml(raw)
    body = article.find("body")
    if body is None:
        raise PaperError("PMC XML has no article body; cannot label it fulltext")
    lines, body_lines = [], []
    for element in article.findall("./front/article-meta/title-group/article-title") + article.findall("./front/article-meta/abstract"):
        lines.append(_clean("".join(element.itertext())))
    for element in body.iter():
        if element.tag in {"title", "p", "table"}:
            text = _clean("".join(element.itertext()))
            if text:
                body_lines.append(text)
    if len(" ".join(body_lines)) < 100:
        raise PaperError("PMC body is too short to establish successful full-text extraction")
    lines.extend(body_lines)
    license_node = article.find("./front/article-meta/permissions/license")
    license_value = None
    if license_node is not None:
        license_value = license_node.get("{http://www.w3.org/1999/xlink}href") or _clean("".join(license_node.itertext()))
    return "\n".join(lines), license_value


def _fetch_provider_paper(paper: dict, dest: Path) -> dict:
    if not isinstance(paper, dict) or paper.get("provider") not in PROVIDERS or not isinstance(paper.get("id"), str):
        raise PaperError("fetch_paper requires a normalized paper from a reviewed provider")
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    stem = hashlib.sha256(paper["id"].encode()).hexdigest()[:24]
    folder = dest / stem
    folder.mkdir(exist_ok=True)
    result = dict(paper)
    text = plain_text(paper.get("abstract", ""))
    level = "abstract" if text else "metadata"
    raw_path, raw_sha256, errors, requests_used = None, None, [], 0
    provider, target = paper["provider"], None
    if provider == "europepmc" and paper.get("is_open_access") is True:
        pmcid = paper.get("pmcid", "")
        if isinstance(pmcid, str) and re.fullmatch(r"PMC\d+", pmcid):
            target = PMC_ROOT + pmcid + "/fullTextXML"
    elif provider == "arxiv":
        identifier = paper.get("arxiv_id", "")
        if isinstance(identifier, str) and re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", identifier):
            target = "https://arxiv.org/html/" + identifier
    if target:
        requests_used += 1
        try:
            raw = _read_url(target)
            raw_path = folder / ("article.xml" if provider == "europepmc" else "article.html")
            raw_path.write_bytes(raw)
            raw_sha256 = hashlib.sha256(raw).hexdigest()
            if provider == "europepmc":
                text, license_value = _pmc_text(raw)
                if license_value:
                    result["license"] = license_value
            else:
                parser = _PlainHTML(article_only=True)
                parser.feed(raw.decode("utf-8"))
                parsed = parser.text()
                if len(parsed) < 500:
                    raise PaperError("arXiv HTML lacks an extractable article; retaining abstract")
                text = parsed
            level = "fulltext"
        except (ValueError, OSError, UnicodeError) as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    if level != "fulltext":
        errors.append("Full text was not acquired; evidence is limited to " + level + ".")
    text_path = folder / "source.txt"
    result.update({"text": text, "raw_path": str(raw_path) if raw_path else None, "raw_sha256": raw_sha256,
                   "text_path": str(text_path), "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                   "access_level": level, "errors": errors, "requests": requests_used,
                   "fetched_at": datetime.now(timezone.utc).isoformat(),
                   "acquired_url": target if level == "fulltext" else paper.get("discovery_url"),
                   "extraction_note": "XML/HTML text extraction preserves paragraph order, not original PDF page numbers or table layout."})
    # This internal fetcher has not verified publication identity. The public
    # acquire_paper wrapper alone publishes the final source.txt/metadata.json
    # after verification or downgrade, including for supplemental candidates.
    return result


def fetch_paper(paper: dict, dest: Path) -> dict:
    """Acquire verified public text, then expose explicit manual access routes."""
    from .paper_access import acquire_paper
    return acquire_paper(paper, dest, legacy_fetch=_fetch_provider_paper)
