"""Bounded public full-text acquisition and manual institutional handoff.

An OA location is only a candidate. Automatic retrieval remains restricted to
reviewed arXiv and Europe PMC endpoints. Browser sessions, library login state
and publisher subscriptions are not represented by this API.
"""
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata
from urllib import parse


MAX_LOCATIONS = 4
MAX_REPOSITORY_FETCHES = 2
MAX_LOCATION_INPUTS = 100
MAX_SAVED_LOCATIONS = 20
XJTU_WEBVPN = "https://webvpn.xjtu.edu.cn/"
XJTU_DATABASES = "https://stat.lib.xjtu.edu.cn/next/resource/databases/navigation"
_ARXIV = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_BODY_FIELDS = ("text", "raw_path", "raw_sha256", "pages", "line_map", "extraction_note", "acquired_url")
_BODY_REFERENCES = (*_BODY_FIELDS[1:], "page_map", "local_text_path", "local_source_path", "fulltext_url")


def _doi(value):
    from .papers import _doi as normalize
    return normalize(value)


def _words(value):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(value or "")).casefold())


def _safe_link(value):
    """Use the same HTTPS/query-token policy as the public OA metadata adapter."""
    from .scholarly_sources import _safe_location_url
    return _safe_location_url(value)


def build_access_options(paper, locations=()):
    """Navigation candidates, never a claim that authentication/access succeeded."""
    options, seen = [], set()

    def add(label, url, kind, requires_auth=False):
        if url and url not in seen:
            seen.add(url)
            options.append({"label": label, "url": url, "kind": kind, "requires_auth": requires_auth})

    doi = _doi(paper.get("doi"))
    title = " ".join(str(paper.get("title") or "").split())[:2000]
    query = doi or ('"' + title.replace('"', "") + '"' if title else "")
    if query:
        add("Google Scholar（DOI 或题名精确检索）",
            "https://scholar.google.com/scholar?" + parse.urlencode({"q": query}), "scholar")
    canonical = "https://doi.org/" + parse.quote(doi, safe="/") if doi else _safe_link(paper.get("url"))
    add("出版商或论文来源页面", canonical, "publisher")
    for location in list(locations)[:MAX_LOCATIONS]:
        if isinstance(location, dict):
            add("开放版本候选（手动打开，尚未核验正文）", _safe_link(location.get("url")), "open_access")
    add("西安交通大学 WebVPN（人工登录接续）", XJTU_WEBVPN, "institutional", True)
    add("西安交通大学图书馆数据库导航", XJTU_DATABASES, "institutional", True)
    return options


def _attempt(provider, status, message, http_status=None):
    result = {"provider": str(provider)[:100], "status": str(status)[:100], "message": str(message)[:1000]}
    if type(http_status) is int:
        result["http_status"] = http_status
    return result


def _failure(provider, exc):
    message = str(exc)
    match = re.search(r"\bHTTP\s+(\d{3})\b", message, re.I)
    code = getattr(exc, "http_status", None) or (int(match.group(1)) if match else None)
    status = getattr(exc, "status", None)
    if not status or status == "access_failed":
        status = {429: "rate_limited", 401: "auth_required", 403: "access_denied",
                  404: "no_open_copy", 410: "no_open_copy"}.get(code)
        if not status:
            status = "connection_error" if re.search(r"connection|timed?\s*out|request failed", message, re.I) else "invalid_response"
    if status == "invalid_response" and re.search(r"identity|identifiers? conflict|title conflicts", message, re.I):
        status = "identity_mismatch"
    # Store categories, not arbitrary exception strings, paths or URLs. Parser
    # and transport errors can contain source bytes or credentials.
    messages = {"rate_limited": "Public source rate limited this acquisition.",
                "auth_required": "Public source requires authentication or valid API configuration.",
                "access_denied": "Public source denied access.",
                "not_found": "No public source record was found.",
                "no_open_copy": "No readable copy was found at this reviewed endpoint.",
                "connection_error": "Public source connection failed or timed out.",
                "identity_mismatch": "Full-text identity did not positively match the selected publication.",
                "invalid_response": "Source response failed format, body or digest validation."}
    safe = messages.get(status, "Public source acquisition could not be verified.")
    if status == "invalid_response" and "encrypted" in message.lower():
        safe = "PDF must be unencrypted before its text can be verified."
    if code:
        safe += f" HTTP {code}."
    return _attempt(provider, status, safe, code)


def _repository_location(value):
    """Extract identifiers, then rebuild canonical endpoints; never fetch this URL."""
    if not isinstance(value, str) or len(value) > 4096:
        return None
    try:
        url = parse.urlsplit(value)
        if (url.scheme not in {"http", "https"} or url.username or url.password
                or url.port not in {None, 80, 443} or url.query or url.fragment):
            return None
    except ValueError:
        return None
    if url.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        match = re.fullmatch(r"/(?:abs|html|pdf)/(" + _ARXIV + r")(?:\.pdf)?/?", url.path)
        if match:
            return "arxiv", match.group(1)
    patterns = {
        "pmc.ncbi.nlm.nih.gov": r"/articles/(PMC\d+)(?:/.*)?",
        "www.ncbi.nlm.nih.gov": r"/pmc/articles/(PMC\d+)(?:/.*)?",
        "europepmc.org": r"/(?:articles|article/PMC)/(PMC\d+)(?:/.*)?",
        "www.europepmc.org": r"/(?:articles|article/PMC)/(PMC\d+)(?:/.*)?",
        "www.ebi.ac.uk": r"/europepmc/webservices/rest/(PMC\d+)/fullTextXML",
    }
    pattern = patterns.get(url.hostname)
    match = re.fullmatch(pattern, url.path) if pattern else None
    return ("europepmc", match.group(1)) if match else None


class _ArticleMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.headings, self.stack, self.heading = {}, [], [], None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            if name in {"citation_title", "citation_doi", "citation_arxiv_id"}:
                self.meta.setdefault(name, []).append(attrs.get("content", ""))
        if tag == "h1" and "article" in self.stack and not any(
                item in self.stack for item in ("nav", "aside", "footer", "script", "style", "form")):
            self.heading = []
        if tag not in {"meta", "link", "br", "hr", "img", "input", "source", "wbr"}:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "h1" and self.heading is not None:
            self.headings.append(" ".join(self.heading))
            self.heading = None
        if tag in self.stack:
            self.stack = self.stack[:len(self.stack) - 1 - self.stack[::-1].index(tag)]

    def handle_data(self, data):
        if self.heading is not None and not any(
                item in self.stack for item in ("script", "style", "nav", "aside", "footer", "form")):
            self.heading.append(data)


def _xml_identity(raw):
    from .papers import PaperError, _xml
    article = _xml(raw)
    meta = article.find("./front/article-meta")
    if meta is None:
        return {}
    result = {"title": " ".join("".join(n.itertext()) for n in meta.findall("title-group/article-title"))}
    for node in meta.findall("article-id"):
        kind, value = node.get("pub-id-type", "").lower(), "".join(node.itertext()).strip()
        if kind == "doi":
            field, value = "doi", _doi(value)
        elif kind in {"pmc", "pmcid"}:
            value = value.upper()
            field, value = "pmcid", "PMC" + value if value.isdigit() else value
        else:
            continue
        if result.get(field) and value and result[field] != value:
            raise PaperError("Conflicting duplicate full-text identifiers", "identity_mismatch")
        result[field] = value or result.get(field)
    result["authors"] = [" ".join(filter(None, [n.findtext("given-names"), n.findtext("surname")]))
                         for n in meta.findall("contrib-group/contrib/name")]
    year = meta.findtext("pub-date/year")
    result["year"] = int(year) if year and year.isdigit() else None
    return result


def _identity_matches(expected, observed):
    from .papers import _conflicting_ids, _publication_identifiers, same_publication
    first, second = _publication_identifiers(expected), _publication_identifiers(observed)
    return not _conflicting_ids(first, second) and same_publication(expected, observed)


def _arxiv_identity(paper):
    value = str(paper.get("arxiv_id") or "").strip()
    if not value:
        repository = _repository_location(paper.get("url"))
        value = repository[1] if repository and repository[0] == "arxiv" else ""
    if not value:
        doi = _doi(paper.get("doi")) or ""
        value = doi.removeprefix("10.48550/arxiv.") if doi.startswith("10.48550/arxiv.") else ""
    value = re.sub(r"^(?:arxiv:\s*|https?://(?:www\.)?arxiv\.org/(?:abs|html|pdf)/)", "", value, flags=re.I)
    value = value.removesuffix(".pdf")
    return value.casefold() if re.fullmatch(_ARXIV, value, re.I) else None


def _arxiv_version_conflict(expected, observed):
    return bool(expected and observed and re.search(r"v\d+$", expected)
                and re.search(r"v\d+$", observed) and expected != observed)


def _check_body_identity(paper, raw, fmt):
    """Return positive identity evidence, rejecting every comparable conflict.

    Title fallback requires the exact NFKC/casefold word sequence, at least
    three words and twelve alphanumeric characters. Punctuation/spacing may
    vary; reordered or mostly overlapping titles do not establish identity.
    """
    from .papers import PaperError, _conflicting_ids, _publication_identifiers
    if fmt == "xml":
        observed = _xml_identity(raw)
        observations = [observed]
        titles = [observed.get("title")]
    else:
        parser = _ArticleMetadata()
        parser.feed(raw.decode("utf-8"))
        observations = [{field: value} for name, field in (
            ("citation_doi", "doi"), ("citation_arxiv_id", "arxiv_id"))
            for value in parser.meta.get(name, []) if value.strip()]
        titles = parser.meta.get("citation_title", []) + parser.headings
    expected_ids = _publication_identifiers(paper)
    observed_ids = set()
    for observed in observations:
        identifiers = _publication_identifiers(observed)
        if (_conflicting_ids(expected_ids, identifiers) or _conflicting_ids(observed_ids, identifiers)
                or _arxiv_version_conflict(_arxiv_identity(paper), _arxiv_identity(observed))):
            raise PaperError("Full-text identifiers conflict with the selected publication", "identity_mismatch")
        observed_ids.update(identifiers)
    expected_title = _words(paper.get("title"))
    normalized_titles = [_words(title) for title in titles if _words(title)]
    if expected_title and any(title != expected_title for title in normalized_titles):
        raise PaperError("Full-text title conflicts with the selected publication", "identity_mismatch")
    matched_ids = expected_ids & observed_ids
    if matched_ids:
        return {"matched_by": "identifier", "identifiers": sorted(matched_ids)}
    if (len(expected_title) >= 3 and len("".join(expected_title)) >= 12
            and expected_title in normalized_titles):
        return {"matched_by": "title"}
    raise PaperError("Full-text identity has no positive identifier or distinctive title match", "identity_mismatch")


def _has_body_beyond_abstract(paper, text):
    body = " ".join(_words(text))
    for known in (paper.get("title"), paper.get("abstract")):
        normalized = " ".join(_words(known))
        if normalized:
            body = body.replace(normalized, " ")
    return len(body.strip()) >= 100


def _checked_pmc_text(raw):
    from .papers import PaperError, _xml, _pmc_text
    body = _xml(raw).find("body")
    paragraphs = [] if body is None else [" ".join("".join(n.itertext()).split())
                                         for n in body.iter() if n.tag in {"p", "table"}]
    if len(" ".join(paragraphs)) < 100:
        raise PaperError("PMC body has insufficient content beyond the front-matter abstract")
    return _pmc_text(raw)


def _verified_provider_result(result, expected):
    """The legacy fetcher must provide bounded body bytes and extracted text."""
    from .papers import MAX_BYTES, PaperError, _PlainHTML
    if result.get("access_level") != "fulltext":
        return None
    if result.get("provider") not in {"arxiv", "europepmc"}:
        raise PaperError("Full-text label has no reviewed acquisition provider")
    path = Path(result.get("raw_path") or "")
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise PaperError("Full-text acquisition has no bounded raw source file")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != result.get("raw_sha256"):
        raise PaperError("Full-text raw source digest does not match")
    fmt = "xml" if result.get("provider") == "europepmc" else "html"
    if fmt == "xml":
        parsed, _ = _checked_pmc_text(raw)
    else:
        parser = _PlainHTML(article_only=True)
        parser.feed(raw.decode("utf-8"))
        parsed = parser.text()
        if len(parsed) < 500 or not _has_body_beyond_abstract(expected, parsed):
            raise PaperError("HTML has no extractable article body beyond the known abstract")
    if not parsed.strip() or result.get("text") != parsed:
        raise PaperError("Full-text source and extracted text do not agree")
    _check_body_identity(expected, raw, fmt)
    return fmt


def _pdf_result(paper, folder):
    from . import paper_input
    from .papers import PaperError
    identifier = str(paper.get("arxiv_id") or "")
    if not re.fullmatch(_ARXIV, identifier):
        raise PaperError("A validated arXiv identifier is required for PDF retrieval")
    url = "https://arxiv.org/pdf/" + identifier
    raw = paper_input._pdf(url)
    if not isinstance(raw, bytes) or len(raw) > paper_input.MAX_PDF or not raw.startswith(b"%PDF"):
        raise PaperError("Returned content is not a bounded PDF")
    try:
        text, pages, mapping = paper_input.pdf_text(raw)
    except Exception as exc:
        # PDF parsers use several exception families; isolate them at this data
        # boundary so malformed input does not abort other acquisitions.
        raise PaperError("PDF text extraction failed: " + type(exc).__name__ + ": " + str(exc)[:300]) from None
    clean = re.sub(r"\[P\d+:L\d+\]\s*", "", text)
    header = " ".join(_words(clean[:16000]))
    title = " ".join(_words(paper.get("title")))
    arxiv_base = re.sub(r"v\d+$", "", identifier)
    printed_id = re.search(r"arxiv\s*:\s*(" + _ARXIV + r")", clean[:16000], re.I)
    if printed_id and (re.sub(r"v\d+$", "", printed_id.group(1)).casefold() != arxiv_base.casefold()
                       or _arxiv_version_conflict(identifier.casefold(), printed_id.group(1).casefold())):
        raise PaperError("PDF arXiv identifier conflicts with the selected publication", "identity_mismatch")
    identity = ((len(title) >= 12 and len(title.split()) >= 3 and title in header)
                or bool(re.search(r"(?<![\w.])" + re.escape(arxiv_base) + r"(?:v\d+)?(?!\d)", clean[:16000]))
                or bool(_doi(paper.get("doi")) and _doi(paper["doi"]) in clean[:16000].casefold()))
    if not identity:
        raise PaperError("PDF identity could not be verified from its title or publication identifiers")
    if not _has_body_beyond_abstract(paper, clean) or not pages or not mapping:
        raise PaperError("PDF lacks sufficient extractable body beyond the known title and abstract")
    raw_path = folder / "paper.pdf"
    raw_path.write_bytes(raw)
    return {"text": text, "pages": pages, "line_map": mapping,
            "raw_path": str(raw_path), "raw_sha256": hashlib.sha256(raw).hexdigest(),
            "access_level": "fulltext", "public": True, "acquired_url": url,
            "extraction_note": "PDF parsed; physical page/extracted line mapping retained. "
                               "Title or identifier matched; equations, figures and reading completeness still need review."}


def _arxiv_metadata(identifier):
    from .papers import PaperError, _read_url, parse_arxiv
    rows = parse_arxiv(_read_url("https://export.arxiv.org/api/query?" + parse.urlencode({"id_list": identifier})))
    if len(rows) != 1:
        raise PaperError("arXiv candidate did not resolve to one publication")
    found = rows[0].get("arxiv_id", "")
    if (re.sub(r"v\d+$", "", found) != re.sub(r"v\d+$", "", identifier)
            or (re.search(r"v\d+$", identifier) and found != identifier)):
        raise PaperError("arXiv metadata identifier conflicts with the open-access candidate")
    return rows[0]


def _pmc_result(expected, pmcid, folder):
    from .papers import PMC_ROOT, PaperError, _read_url
    url = PMC_ROOT + pmcid + "/fullTextXML"
    raw = _read_url(url)
    observed = _xml_identity(raw)
    if observed.get("pmcid") and observed["pmcid"] != pmcid:
        raise PaperError("PMC full-text identifier conflicts with the open-access location")
    observed["pmcid"] = pmcid
    if not _identity_matches(expected, observed):
        raise PaperError("PMC full-text identity could not be matched to the selected publication")
    _check_body_identity(expected, raw, "xml")
    text, license_value = _checked_pmc_text(raw)
    raw_path = folder / "article.xml"
    raw_path.write_bytes(raw)
    result = {"text": text, "raw_path": str(raw_path), "raw_sha256": hashlib.sha256(raw).hexdigest(),
              "access_level": "fulltext", "public": True, "acquired_url": url, "pmcid": pmcid,
              "extraction_note": "Reviewed Europe PMC XML body and publication identity verified. "
                                 "Paragraph order is retained; original PDF pagination/layout is unavailable."}
    if license_value:
        result["license"] = license_value
    return result


def _repository_key(repository):
    """All arXiv versions/representations share one retry budget per acquisition."""
    if not repository:
        return None
    source, identifier = repository
    return source, re.sub(r"v\d+$", "", identifier).casefold() if source == "arxiv" else identifier


def _prepared_locations(items):
    """Sanitize a bounded metadata set before prioritizing reviewed repositories."""
    from .papers import PMC_ROOT
    from .scholarly_sources import _prioritized_locations
    if not isinstance(items, list):
        return []
    unique = {}
    for item in items[:MAX_LOCATION_INPUTS]:
        if not isinstance(item, dict):
            continue
        url = _safe_link(item.get("url"))
        repository = _repository_location(item.get("url"))
        if not url and repository:
            # Legacy metadata sometimes uses HTTP for a known repository. Only
            # its validated identifier is used to rebuild a canonical HTTPS URL.
            source, identifier = repository
            url = ("https://arxiv.org/pdf/" + identifier if source == "arxiv"
                   else PMC_ROOT + identifier + "/fullTextXML")
        if not url or url in unique:
            continue
        clean = {"url": url}
        for field in ("provider", "format", "version", "license"):
            value = item.get(field)
            clean[field] = value[:300 if field == "license" else 100] if isinstance(value, str) else None
        unique[url] = clean
    return _prioritized_locations(list(unique.values()))[:MAX_SAVED_LOCATIONS]


def _body_copy_details(acquired, fmt, locations):
    """Bind version/license only to the exact repository copy actually read.

    The PMC identifier denotes its XML/PDF manifestation; arXiv version suffixes
    must also agree here even though retry deduplication ignores those suffixes.
    Conflicting candidate labels remain unknown instead of choosing the first.
    """
    repository = _repository_location(acquired.get("acquired_url"))
    matches = [item for item in locations if repository and _repository_location(item["url"]) == repository]
    details = {}
    for field in ("version", "license"):
        values = {item[field] for item in matches if item.get(field)}
        details[field] = next(iter(values)) if len(values) == 1 else None
    if fmt == "xml":
        # The license attached to these verified bytes is stronger evidence than
        # a discovery record, and an unrelated publisher license is never used.
        _, raw_license = _checked_pmc_text(Path(acquired["raw_path"]).read_bytes())
        if raw_license:
            details["license"] = raw_license
    return details


def acquire_paper(paper, dest, *, legacy_fetch):
    """Acquire verified public bodies with one bounded supplemental DOI lookup.

    Discovery and lookup share four considered repository locations and at most
    two supplemental repository fetches. A rate-limited repository is blocked
    for the remainder of this acquisition, including all arXiv versions.
    """
    from .papers import PaperError, plain_text
    if not isinstance(paper, dict) or not isinstance(paper.get("id"), str):
        raise PaperError("acquire_paper requires a normalized publication")
    dest = Path(dest).resolve()
    folder = dest / hashlib.sha256(paper["id"].encode()).hexdigest()[:24]
    folder.mkdir(parents=True, exist_ok=True)
    result = legacy_fetch(paper, dest)
    requests_used = int(result.get("requests", 0))
    attempts, errors, blocked, tried, considered, noted_manual = [], [], set(), set(), set(), set()
    locations = _prepared_locations(paper.get("oa_locations"))
    verified_format, route, repository_fetches = None, "manual_access", 0
    provider = paper.get("provider", "unknown")
    public = paper.get("public") is not False and result.get("public") is not False

    def clear_body_references():
        for field in _BODY_REFERENCES:
            result.pop(field, None)
        result["version"], result["license"] = None, None

    def downgrade():
        clear_body_references()
        result["text"] = plain_text(paper.get("abstract", ""))
        result["access_level"] = "abstract" if result["text"] else "metadata"

    def failure(source, exc):
        entry = _failure(source, exc)
        attempts.append(entry)
        errors.append(entry["message"])
        if entry["status"] == "rate_limited":
            blocked.add(source)
        return entry

    def legacy_failures(record, source):
        for message in record.get("errors", [])[:4]:
            if not str(message).startswith("Full text was not acquired"):
                failure(source, PaperError(str(message)))

    def accept(acquired, fmt, selected_route):
        nonlocal verified_format, route
        body = {key: acquired[key] for key in _BODY_FIELDS if key in acquired}
        details = _body_copy_details(acquired, fmt, locations)
        clear_body_references()
        result.update(body)
        if fmt != "pdf":
            result.pop("pages", None)
            result.pop("line_map", None)
        for field in ("arxiv_id", "pmcid"):
            if acquired.get(field) and not result.get(field):
                result[field] = acquired[field]
        result.update(details, access_level="fulltext", public=public and acquired.get("public") is not False)
        result["fulltext_url"] = result.get("acquired_url")
        verified_format, route = fmt, selected_route

    try:
        fmt = _verified_provider_result(result, paper)
        if fmt:
            accept(dict(result), fmt, provider + "_" + fmt)
            attempts.append(_attempt(provider, "fulltext_acquired", "Reviewed public body parsed and positively matched."))
    except (ValueError, OSError, UnicodeError) as exc:
        failure(provider, exc)
    if not verified_format:
        legacy_failures(result, provider)
        downgrade()
        if not attempts:
            attempts.append(_attempt(provider, result["access_level"] + "_only",
                                     "The discovery record does not establish full-text access."))

    primary_id = paper.get("arxiv_id") if provider == "arxiv" else paper.get("pmcid")
    if requests_used and provider in {"arxiv", "europepmc"} and primary_id:
        tried.add(_repository_key((provider, primary_id)))
    if not verified_format and provider == "arxiv" and provider not in blocked:
        identifier = paper.get("arxiv_id")
        if isinstance(identifier, str) and re.fullmatch(_ARXIV, identifier):
            tried.add(_repository_key(("arxiv", identifier)))
            requests_used += 1
            try:
                accept(_pdf_result(paper, folder), "pdf", "arxiv_pdf")
                attempts.append(_attempt("arxiv", "fulltext_acquired", "Official arXiv PDF parsed and identity checked."))
            except (ValueError, OSError, UnicodeError) as exc:
                failure("arxiv", exc)

    def try_locations(candidates):
        nonlocal requests_used, repository_fetches
        for location in candidates:
            if verified_format:
                break
            repository = _repository_location(location["url"])
            if not repository:
                if location["url"] not in noted_manual and len(noted_manual) < MAX_LOCATIONS:
                    noted_manual.add(location["url"])
                    attempts.append(_attempt(location.get("provider") or "open_access", "unsupported_host",
                                             "Manual candidate only; this host/path is not approved for automatic retrieval."))
                continue
            source, identifier = repository
            key = _repository_key(repository)
            if key in tried or source in blocked:
                continue
            if len(considered) >= MAX_LOCATIONS or repository_fetches >= MAX_REPOSITORY_FETCHES:
                attempts.append(_attempt("open_access", "candidate_limit", "Shared automatic repository budget reached."))
                break
            considered.add(key)
            tried.add(key)
            repository_fetches += 1
            try:
                if source == "europepmc":
                    requests_used += 1
                    acquired = _pmc_result(paper, identifier, folder)
                    fmt = "xml"
                else:
                    requests_used += 1
                    candidate = _arxiv_metadata(identifier)
                    if not _identity_matches(paper, candidate):
                        raise PaperError("Candidate identity conflicts with the selected publication", "identity_mismatch")
                    acquired = legacy_fetch(candidate, dest / "open-access")
                    requests_used += int(acquired.get("requests", 0))
                    fmt = None
                    try:
                        fmt = _verified_provider_result(acquired, candidate)
                    except (ValueError, OSError, UnicodeError) as exc:
                        failure(source, exc)
                    if not fmt:
                        legacy_failures(acquired, source)
                        if source in blocked:
                            continue
                        requests_used += 1
                        acquired = {**candidate, **_pdf_result(candidate, folder)}
                        fmt = "pdf"
                accept(acquired, fmt, "open_access_" + source + "_" + fmt)
                attempts.append(_attempt(source, "fulltext_acquired", "Candidate identity matched and reviewed public body parsed."))
            except (ValueError, OSError, UnicodeError) as exc:
                failure(source, exc)

    if not verified_format and locations:
        attempts.append(_attempt(provider, "candidates_found", "Discovery OA links are candidates pending body verification."))
        try_locations(locations)
    doi = _doi(paper.get("doi"))
    if not verified_format and doi:
        try:
            from .scholarly_sources import lookup_open_access
            lookup = lookup_open_access(doi)
            if not isinstance(lookup, dict) or not isinstance(lookup.get("locations"), list):
                raise PaperError("Open-access lookup returned an invalid candidate response")
            for item in lookup.get("attempts", [])[:8]:
                if not isinstance(item, dict):
                    continue
                status = item.get("status", "invalid_response")
                source = item.get("provider", "open_access")
                if (status not in {"not_configured", "invalid_configuration"}
                        and not (status == "auth_required" and item.get("http_status") is None)):
                    requests_used += 1
                if status in {"candidates_found", "no_open_access", "not_configured"}:
                    attempts.append(_attempt(source, status, {
                        "candidates_found": "DOI lookup returned unverified OA candidates.",
                        "no_open_access": "This source returned no open-access candidates.",
                        "not_configured": "Optional OA lookup is not configured."}[status]))
                else:
                    failure(source, PaperError("OA lookup failed", status, item.get("http_status")))
            supplemental = _prepared_locations(lookup["locations"])
            locations = _prepared_locations(locations + supplemental)
            try_locations(supplemental)
        except (ValueError, OSError, ImportError) as exc:
            failure("open_access", exc)

    if verified_format:
        status = "fulltext_acquired"
        reason = "已从审核过的公开来源取得并解析正文；校验不代表公式、图表或全文阅读已完成。"
    else:
        downgrade()
        failed = any(a["status"] in {"rate_limited", "auth_required", "access_denied", "connection_error",
                                     "invalid_response", "identity_mismatch"} for a in attempts)
        status = "abstract_only" if result["access_level"] == "abstract" else ("access_failed" if failed else "metadata_only")
        reason = "尚未取得可核验全文。可人工打开学术搜索、出版商或学校入口；学校登录与订阅权限尚未检查。取得文件后请通过私有上传入口导入。"
        errors.append("Full text was not acquired; evidence is limited to " + result["access_level"] + ".")
    result["acquisition"] = {"status": status, "route": route, "attempts": attempts,
                             "verified_format": verified_format, "reason": reason}
    if locations or "oa_locations" in paper:
        result["oa_locations"] = locations
    result["access_options"] = build_access_options(paper, locations)
    text_path = folder / "source.txt"
    text_path.write_text(result.get("text", ""), encoding="utf-8", newline="\n")
    result.update(text_path=str(text_path), content_sha256=hashlib.sha256(result.get("text", "").encode("utf-8")).hexdigest(),
                  requests=requests_used, errors=errors, fetched_at=datetime.now(timezone.utc).isoformat())
    (folder / "metadata.json").write_text(json.dumps({k: v for k, v in result.items() if k != "text"}, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
