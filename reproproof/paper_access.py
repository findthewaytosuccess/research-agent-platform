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
XJTU_WEBVPN = "https://webvpn.xjtu.edu.cn/"
XJTU_DATABASES = "https://stat.lib.xjtu.edu.cn/next/resource/databases/navigation"
_ARXIV = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"
_BODY_FIELDS = ("text", "raw_path", "raw_sha256", "pages", "line_map", "extraction_note", "acquired_url")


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
    # Only reviewed endpoint errors reach here. Never persist a transport URL
    # containing API credentials or a browser session token.
    message = re.sub(r"https?://\S+", "[source URL omitted]", message)
    return _attempt(provider, status, message or type(exc).__name__, code)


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
        self.meta, self.heading, self.in_heading = {}, [], False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            if name in {"citation_title", "citation_doi", "citation_arxiv_id"}:
                self.meta[name] = attrs.get("content", "")
        if tag == "h1":
            self.in_heading = True

    def handle_endtag(self, tag):
        if tag == "h1":
            self.in_heading = False

    def handle_data(self, data):
        if self.in_heading:
            self.heading.append(data)


def _xml_identity(raw):
    from .papers import _xml
    article = _xml(raw)
    meta = article.find("./front/article-meta")
    if meta is None:
        return {}
    result = {"title": " ".join("".join(n.itertext()) for n in meta.findall("title-group/article-title"))}
    for node in meta.findall("article-id"):
        kind, value = node.get("pub-id-type", "").lower(), "".join(node.itertext()).strip()
        if kind == "doi":
            result["doi"] = _doi(value)
        elif kind in {"pmc", "pmcid"}:
            value = value.upper()
            result["pmcid"] = "PMC" + value if value.isdigit() else value
    result["authors"] = [" ".join(filter(None, [n.findtext("given-names"), n.findtext("surname")]))
                         for n in meta.findall("contrib-group/contrib/name")]
    year = meta.findtext("pub-date/year")
    result["year"] = int(year) if year and year.isdigit() else None
    return result


def _identity_matches(expected, observed):
    from .papers import _conflicting_ids, _publication_identifiers, same_publication
    first, second = _publication_identifiers(expected), _publication_identifiers(observed)
    return not _conflicting_ids(first, second) and same_publication(expected, observed)


def _check_body_identity(paper, raw, fmt):
    """Reject identifiers/titles that contradict a reviewed identifier endpoint."""
    from .papers import PaperError, _conflicting_ids, _publication_identifiers
    if fmt == "xml":
        observed = _xml_identity(raw)
    else:
        parser = _ArticleMetadata()
        parser.feed(raw.decode("utf-8"))
        observed = {"title": parser.meta.get("citation_title") or " ".join(parser.heading),
                    "doi": _doi(parser.meta.get("citation_doi")),
                    "arxiv_id": parser.meta.get("citation_arxiv_id")}
    if _conflicting_ids(_publication_identifiers(paper), _publication_identifiers(observed)):
        raise PaperError("Full-text identifiers conflict with the selected publication")
    expected_title, observed_title = _words(paper.get("title")), _words(observed.get("title"))
    if expected_title and observed_title:
        overlap = len(set(expected_title) & set(observed_title)) / len(set(expected_title))
        if overlap < 0.8:
            raise PaperError("Full-text title conflicts with the selected publication")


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
    if printed_id and re.sub(r"v\d+$", "", printed_id.group(1)).casefold() != arxiv_base.casefold():
        raise PaperError("PDF arXiv identifier conflicts with the selected publication")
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


def acquire_paper(paper, dest, *, legacy_fetch):
    """Acquire approved public text, otherwise preserve evidence and manual routes.

    Called only by the existing network-enabled acquisition node. This function
    never authenticates to a publisher or infers institutional entitlement.
    """
    from .papers import PaperError, plain_text
    if not isinstance(paper, dict) or not isinstance(paper.get("id"), str):
        raise PaperError("acquire_paper requires a normalized publication")
    dest = Path(dest).resolve()
    folder = dest / hashlib.sha256(paper["id"].encode()).hexdigest()[:24]
    folder.mkdir(parents=True, exist_ok=True)
    result = legacy_fetch(paper, dest)
    attempts, locations, requests_used = [], [], int(result.get("requests", 0))
    errors = list(result.get("errors", []))
    verified_format, route = None, "manual_access"
    provider = paper.get("provider", "unknown")

    def downgrade():
        result["text"] = plain_text(paper.get("abstract", ""))
        result["access_level"] = "abstract" if result["text"] else "metadata"

    try:
        verified_format = _verified_provider_result(result, paper)
    except (ValueError, OSError, UnicodeError) as exc:
        errors.append(str(exc))
        attempts.append(_failure(provider, exc))
        downgrade()
    if verified_format:
        route = provider + "_" + verified_format
        result["public"] = True  # Only a reviewed public endpoint reaches this branch.
        attempts.append(_attempt(provider, "fulltext_acquired", "Reviewed public body parsed and checked."))
    else:
        for message in result.get("errors", []):
            if not str(message).startswith("Full text was not acquired"):
                attempts.append(_failure(provider, PaperError(str(message))))
        if not attempts:
            attempts.append(_attempt(provider, result.get("access_level", "metadata") + "_only",
                                     "The discovery record does not establish full-text access."))

    blocked_arxiv = provider == "arxiv" and any(a["status"] == "rate_limited" for a in attempts)
    tried = set()
    if not verified_format and provider == "arxiv" and not blocked_arxiv:
        identifier = paper.get("arxiv_id")
        if isinstance(identifier, str) and re.fullmatch(_ARXIV, identifier):
            tried.add(("arxiv", identifier))
            requests_used += 1
            try:
                result.update(_pdf_result(paper, folder))
                verified_format, route = "pdf", "arxiv_pdf"
                attempts.append(_attempt("arxiv", "fulltext_acquired", "Official arXiv PDF parsed and identity checked."))
            except (ValueError, OSError, UnicodeError) as exc:
                errors.append(str(exc))
                failure = _failure("arxiv", exc)
                attempts.append(failure)
                blocked_arxiv = failure["status"] == "rate_limited"

    doi = _doi(paper.get("doi"))
    provided_locations = paper.get("oa_locations")
    if not isinstance(provided_locations, list):
        provided_locations = []
    if not verified_format and (doi or provided_locations):
        try:
            if provided_locations:
                candidate_locations = provided_locations
                attempts.append(_attempt(provider, "candidates_found",
                                         "Reusing discovery OA locations; candidate links do not establish full-text access."))
            else:
                from .scholarly_sources import lookup_open_access
                lookup = lookup_open_access(doi)
                if not isinstance(lookup, dict) or not isinstance(lookup.get("locations"), list):
                    raise PaperError("Open-access lookup returned an invalid candidate response")
                for item in lookup.get("attempts", [])[:8]:
                    if isinstance(item, dict):
                        attempts.append(_attempt(item.get("provider", "open_access"), item.get("status", "invalid_response"),
                                                 item.get("message", ""), item.get("http_status")))
                        if item.get("status") != "not_configured":
                            requests_used += 1
                candidate_locations = lookup["locations"]
            locations = [item for item in candidate_locations[:MAX_LOCATIONS] if isinstance(item, dict)]
            if len(candidate_locations) > MAX_LOCATIONS:
                attempts.append(_attempt("open_access", "candidate_limit", "Only the first bounded set of OA locations was considered."))
        except (ValueError, OSError, ImportError) as exc:
            errors.append(str(exc))
            attempts.append(_failure("open_access", exc))

        fetched = 0
        for location in locations:
            repository = _repository_location(location.get("url"))
            if not repository:
                attempts.append(_attempt(location.get("provider", "open_access"), "unsupported_host",
                                         "Location is a manual candidate; this host/path is not approved for automatic retrieval."))
                continue
            source, identifier = repository
            if repository in tried or (source == "arxiv" and blocked_arxiv):
                continue
            if fetched >= MAX_REPOSITORY_FETCHES:
                attempts.append(_attempt("open_access", "candidate_limit", "Automatic repository candidate limit reached."))
                break
            tried.add(repository)
            fetched += 1
            try:
                if source == "europepmc":
                    requests_used += 1
                    acquired = _pmc_result(paper, identifier, folder)
                    fmt = "xml"
                else:
                    requests_used += 1
                    candidate = _arxiv_metadata(identifier)
                    if not _identity_matches(paper, candidate):
                        attempts.append(_attempt("arxiv", "identity_mismatch", "Candidate metadata does not match the selected publication."))
                        continue
                    acquired = legacy_fetch(candidate, dest / "open-access")
                    requests_used += int(acquired.get("requests", 0))
                    fmt = _verified_provider_result(acquired, candidate)
                    if not fmt:
                        failures = [_failure("arxiv", PaperError(str(e))) for e in acquired.get("errors", [])
                                    if not str(e).startswith("Full text was not acquired")]
                        attempts.extend(failures)
                        if any(a["status"] == "rate_limited" for a in failures):
                            blocked_arxiv = True
                            continue
                        requests_used += 1
                        acquired = {**candidate, **_pdf_result(candidate, folder)}
                        fmt = "pdf"
                for field in _BODY_FIELDS:
                    if field in acquired:
                        result[field] = acquired[field]
                for field in ("arxiv_id", "pmcid"):
                    if acquired.get(field) and not result.get(field):
                        result[field] = acquired[field]
                if acquired.get("license") or location.get("license"):
                    result["license"] = acquired.get("license") or location["license"]
                if isinstance(location.get("version"), str) and location["version"]:
                    result["version"] = location["version"][:100]
                result.update(access_level="fulltext", public=True)
                verified_format, route = fmt, "open_access_" + source + "_" + fmt
                attempts.append(_attempt(source, "fulltext_acquired", "Candidate identity matched and reviewed public body parsed."))
                break
            except (ValueError, OSError, UnicodeError) as exc:
                errors.append(str(exc))
                failure = _failure(source, exc)
                if "identity" in str(exc).lower() or "conflict" in str(exc).lower():
                    failure["status"] = "identity_mismatch"
                attempts.append(failure)
                if source == "arxiv" and failure["status"] == "rate_limited":
                    blocked_arxiv = True

    if verified_format:
        status = "fulltext_acquired"
        reason = "已从审核过的公开来源取得并解析正文；校验不代表公式、图表或全文阅读已完成。"
        errors = [e for e in errors if not str(e).startswith("Full text was not acquired")]
    else:
        downgrade()
        failed = any(a["status"] in {"rate_limited", "auth_required", "access_denied", "connection_error",
                                     "invalid_response", "identity_mismatch"} for a in attempts)
        status = "abstract_only" if result["access_level"] == "abstract" else ("access_failed" if failed else "metadata_only")
        reason = "尚未取得可核验全文。可人工打开学术搜索、出版商或学校入口；学校登录与订阅权限尚未检查。取得文件后请通过私有上传入口导入。"
        if not any(str(e).startswith("Full text was not acquired") for e in errors):
            errors.append("Full text was not acquired; evidence is limited to " + result["access_level"] + ".")
    result["acquisition"] = {"status": status, "route": route, "attempts": attempts,
                             "verified_format": verified_format, "reason": reason}
    result["access_options"] = build_access_options(paper, locations)
    text_path = folder / "source.txt"
    text_path.write_text(result.get("text", ""), encoding="utf-8", newline="\n")
    result.update(text_path=str(text_path), content_sha256=hashlib.sha256(result.get("text", "").encode("utf-8")).hexdigest(),
                  requests=requests_used, errors=errors, fetched_at=datetime.now(timezone.utc).isoformat())
    (folder / "metadata.json").write_text(json.dumps({k: v for k, v in result.items() if k != "text"}, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
