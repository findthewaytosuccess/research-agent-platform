"""Bounded OpenAlex discovery and DOI-based open-access location lookup.

Locations are public-link candidates, not acquired full text or a permission to
reuse it. This module never opens those links or follows authentication redirects.
"""
from datetime import datetime, timezone
from http.client import HTTPException
import ipaddress
from itertools import islice
import json
import os
import re
from urllib import error, parse, request


MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = 15
MAX_LOCATIONS = 20
MAX_ABSTRACT_POSITIONS = 12000
MAX_ABSTRACT_CHARS = 60000
OPENALEX_ROOT = "https://api.openalex.org"
UNPAYWALL_ROOT = "https://api.unpaywall.org"
_SELECT = ("id,doi,title,publication_year,authorships,primary_location,locations,"
           "open_access,best_oa_location,cited_by_count,abstract_inverted_index,has_content,content_urls")


class SourceError(ValueError):
    """A public, credential-free source failure suitable for displaying in a UI."""

    def __init__(self, message, status="invalid_response", http_status=None):
        super().__init__(message)
        self.status = status
        self.http_status = http_status


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_failure(provider, code):
    if code == 429:
        status, message = "rate_limited", "API rate or daily budget limit reached"
    elif code in (401, 403):
        status, message = "auth_required", "API authentication or access configuration is required"
    elif code == 404:
        status, message = "not_found", "No matching source record was found"
    elif 300 <= code < 400:
        status, message = "redirect_blocked", "API redirect was not followed"
    elif code in (400, 422):
        status, message = "invalid_request", "API request or contact configuration was rejected"
    elif code == 410:
        status, message = "endpoint_unavailable", "API endpoint is no longer available"
    elif code >= 500:
        status, message = "source_unavailable", "API is temporarily unavailable"
    else:
        status, message = "connection_error", "API request failed"
    return SourceError(f"{provider}: {message} (HTTP {code}).", status, code)


def _request_json(provider, path, params=None):
    roots = {"openalex": OPENALEX_ROOT, "unpaywall": UNPAYWALL_ROOT}
    if (provider not in roots or not isinstance(path, str)
            or not path.startswith("/works" if provider == "openalex" else "/v2/")
            or any(c in path for c in "?#\\\r\n")):
        raise SourceError("Only reviewed scholarly API endpoints are permitted.", "invalid_request")
    url = roots[provider] + path
    if params:
        url += "?" + parse.urlencode(params)
    headers = {"Accept": "application/json", "Accept-Encoding": "identity",
               "User-Agent": "ReproProof-public-research/0.3"}
    key = os.environ.get("OPENALEX_API_KEY", "").strip() if provider == "openalex" else ""
    if key:
        if len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
            raise SourceError("OpenAlex API key configuration is invalid.", "auth_required")
        headers["Authorization"] = "Bearer " + key
    try:
        req = request.Request(url, headers=headers)
        from .provider_health import outbound
        outbound()
        with request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT) as response:
            length = response.headers.get("Content-Length")
            if length is not None:
                try:
                    length = int(length)
                except (TypeError, ValueError):
                    raise SourceError("Scholarly API returned an invalid response length.") from None
                if length < 0:
                    raise SourceError("Scholarly API returned an invalid response length.")
                if length > MAX_BYTES:
                    raise SourceError("Scholarly API response exceeds the size limit.", "response_too_large")
            body = response.read(MAX_BYTES + 1)
    except error.HTTPError as exc:
        # Never include the URL, response body, email, key, or original exception.
        code = exc.code
        exc.close()
        from .provider_health import retry_seconds
        failure=_http_failure(provider,code);failure.retry_after=retry_seconds(exc.headers.get("Retry-After") if exc.headers else None)
        raise failure from None
    except (error.URLError, OSError, TimeoutError, HTTPException):
        raise SourceError(f"{provider}: API connection failed or timed out.", "connection_error") from None
    if len(body) > MAX_BYTES:
        raise SourceError("Scholarly API response exceeds the size limit.", "response_too_large")
    if length is not None and len(body) != length:
        raise SourceError(f"{provider}: API response was incomplete.", "connection_error")
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise SourceError(f"{provider}: API returned invalid JSON.") from None
    if not isinstance(data, dict):
        raise SourceError(f"{provider}: API response is not a JSON object.")
    if data.get("error"):
        raise SourceError(f"{provider}: API returned an error instead of a record.")
    return data


def _text(value, maximum=2000):
    return " ".join(value.split())[:maximum] if isinstance(value, str) else ""


def _normalized_doi(value):
    from .papers import _doi

    if not isinstance(value, str) or len(value) > 2048:
        return None
    value = value.strip()
    if value.lower().startswith("doi:"):
        value = value[4:].strip()
    if value.lower().startswith(("http://", "https://")):
        try:
            parts = parse.urlsplit(value)
            if (parts.hostname not in {"doi.org", "dx.doi.org"} or parts.query
                    or parts.fragment or parts.username is not None or parts.password is not None
                    or parts.port not in {None, 80, 443}):
                return None
        except ValueError:
            return None
    if any(ord(c) < 33 or ord(c) == 127 for c in value):
        return None
    return _doi(value)


def _safe_location_url(value):
    """Retain only noncredential HTTPS links; this does not authorize fetching."""
    if (not isinstance(value, str) or len(value) > 4096
            or any(ord(c) <= 32 or ord(c) == 127 for c in value) or "\\" in value):
        return None
    try:
        parts = parse.urlsplit(value)
        host = (parts.hostname or "").rstrip(".").lower()
        if (parts.scheme != "https" or not host or parts.username is not None
                or parts.password is not None or parts.port not in {None, 443}
                or "%" in host or host == "localhost"
                or host.endswith((".localhost", ".local", ".internal", ".home", ".lan"))):
            return None
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if ("." not in host or re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host)
                    or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
                               for label in host.encode("idna").decode("ascii").split("."))):
                return None
        else:
            if not address.is_global or address.is_multicast:
                return None
        # Signed URLs, institutional sessions and contact information must not be
        # persisted as supposedly public OA locations. Decode parameter names.
        for key, _ in parse.parse_qsl(parts.query.replace(";", "&"), keep_blank_values=True,
                                      max_num_fields=100):
            key = re.sub(r"[^a-z0-9]", "", parse.unquote(key).lower())
            if (key in {"key", "auth", "jwt", "code", "email", "sig", "policy", "samlrequest", "samlresponse"}
                    or key.startswith(("xamz", "xgoog"))
                    or any(term in key for term in ("token", "apikey", "password", "passwd", "secret",
                                                    "credential", "signature", "session", "ticket", "authorization",
                                                    "accesskey"))):
                return None
        return parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    except (ValueError, UnicodeError):
        return None


def _prioritized_locations(locations):
    """Keep reviewed repositories visible within the existing output budget.

    This classifies sanitized links only; the acquisition module still rebuilds
    the official endpoint and validates publication identity before fetching.
    """
    from .paper_access import _repository_key, _repository_location

    unique = {}
    for location in locations:
        unique.setdefault(location["url"], location)
    representatives, aliases, manual, repositories = [], [], [], set()
    for location in unique.values():
        key = _repository_key(_repository_location(location["url"]))
        if key is None:
            manual.append(location)
        elif key in repositories:
            aliases.append(location)
        else:
            repositories.add(key)
            representatives.append(location)
    # Keep precise versions/representations for provenance, but do not let
    # aliases of one paper crowd another reviewed repository out of the cap.
    return (representatives + aliases + manual)[:MAX_LOCATIONS]


def _has_reviewed_location(locations):
    from .paper_access import _repository_location

    return any(_repository_location(location["url"]) is not None for location in locations)


def _locations(copies, provider):
    result, seen = [], set()
    for item in islice(copies, 100):
        if not isinstance(item, dict):
            continue
        fields = (("pdf_url", "pdf"), ("landing_page_url", "html")) if provider == "openalex" else (
            ("url_for_pdf", "pdf"), ("url_for_landing_page", "html"))
        for field, kind in fields:
            url = _safe_location_url(item.get(field))
            if not url or url in seen:
                continue
            result.append({"url": url, "format": kind, "provider": provider,
                           "version": _text(item.get("version"), 100) or None,
                           "license": _text(item.get("license"), 300) or None})
            seen.add(url)
    # Inspect at most 100 metadata objects (two links each), then apply the
    # unchanged 20-location cap. Early truncation can hide a valid repository
    # behind publisher landing pages even though no extra requests are needed.
    return _prioritized_locations(result)


def _openalex_locations(work):
    copies = []
    best = work.get("best_oa_location")
    if isinstance(best, dict) and best.get("is_oa") is not False:
        copies.append(best)
    primary = work.get("primary_location")
    if isinstance(primary, dict) and primary.get("is_oa") is True:
        copies.append(primary)
    others = work.get("locations")
    if isinstance(others, list):
        copies.extend(item for item in others[:100] if isinstance(item, dict) and item.get("is_oa") is True)
    return _locations(copies, "openalex")


def _abstract(index):
    if not isinstance(index, dict):
        return ""
    words, inspected = {}, 0
    for word, positions in islice(index.items(), MAX_ABSTRACT_POSITIONS):
        if not isinstance(word, str) or not word or len(word) > 1000 or not isinstance(positions, list):
            continue
        for position in positions[:max(0, MAX_ABSTRACT_POSITIONS - inspected)]:
            inspected += 1
            if type(position) is int and 0 <= position < MAX_ABSTRACT_POSITIONS:
                words.setdefault(position, word)
        if inspected >= MAX_ABSTRACT_POSITIONS:
            break
    return " ".join(words[position] for position in sorted(words))[:MAX_ABSTRACT_CHARS]


def search_openalex(query, limit=5):
    """Return normalized paper metadata; OA URLs remain unfetched candidates."""
    from .papers import _paper

    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 600:
        raise SourceError("query must contain 1–600 characters.", "invalid_request")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise SourceError("limit must be an integer in [1,100].", "invalid_request")
    params = {"search": query.strip(), "per_page": limit, "select": _SELECT}
    discovery_url = OPENALEX_ROOT + "/works?" + parse.urlencode(params)
    data = _request_json("openalex", "/works", params)
    items = data.get("results")
    if not isinstance(items, list):
        raise SourceError("OpenAlex response lacks a results list.")
    result = []
    for item in items[:limit]:
        if not isinstance(item, dict) or not _text(item.get("title")):
            continue
        doi = _normalized_doi(item.get("doi"))
        identifier = item.get("id")
        identifier = identifier if isinstance(identifier, str) and re.fullmatch(r"https://openalex\.org/W\d+", identifier) else None
        primary = item.get("primary_location") if isinstance(item.get("primary_location"), dict) else {}
        source = primary.get("source") if isinstance(primary.get("source"), dict) else {}
        authorships = item.get("authorships") if isinstance(item.get("authorships"), list) else []
        authors = [_text(entry["author"].get("display_name"), 500) for entry in authorships[:500]
                   if isinstance(entry, dict) and isinstance(entry.get("author"), dict)]
        locations = _openalex_locations(item)
        oa = item.get("open_access") if isinstance(item.get("open_access"), dict) else {}
        year = item.get("publication_year")
        year = year if type(year) is int and 1000 <= year <= 9999 else None
        citations = item.get("cited_by_count")
        citations = citations if type(citations) is int and 0 <= citations < 2 ** 63 else None
        url = "https://doi.org/" + parse.quote(doi, safe="/") if doi else identifier or _safe_location_url(primary.get("landing_page_url"))
        result.append(_paper("openalex", _text(item["title"], 2000), authors, year, doi, url,
            _abstract(item.get("abstract_inverted_index")), discovery_url=discovery_url,
            openalex_id=identifier, oa_locations=locations, is_open_access=oa.get("is_oa") is True,
            has_content=item.get("has_content"), content_urls=item.get("content_urls"),
            oa_status=_text(oa.get("oa_status"), 100) or None,
            license=None, version=None,
            venue=_text(source.get("display_name"), 500) or None, cited_by_count=citations,
            retrieved_at=datetime.now(timezone.utc).isoformat()))
    return result


def _attempt(provider, locations):
    return {"provider": provider, "status": "candidates_found" if locations else "no_open_access",
            "message": (("Public open-access link candidates found; full text has not been acquired."
                         if _has_reviewed_location(locations) else
                         "Public links found, but none maps to a reviewed automatic repository; manual access only.")
                        if locations else "Record found, but no usable public open-access location was returned.")}


def _failed_attempt(provider, exc):
    attempt = {"provider": provider, "status": exc.status, "message": str(exc)}
    if exc.http_status is not None:
        attempt["http_status"] = exc.http_status
    return attempt


def _verify_doi_identity(data, doi, provider):
    returned = _normalized_doi(data.get("doi")) if isinstance(data, dict) else None
    if not returned:
        raise SourceError(f"{provider}: DOI lookup response lacks a valid DOI.")
    if returned != doi:
        raise SourceError(f"{provider}: DOI lookup returned a different work; its locations were rejected.",
                          "identity_mismatch")


def lookup_open_access(doi):
    """Look up a DOI in OpenAlex, optionally falling back to Unpaywall.

    One OpenAlex request and at most one configured Unpaywall request are made;
    a publisher-only result does not suppress the repository fallback. Failure,
    an absent record and a record with only manual links remain distinguishable.
    No API response body or credential is returned.
    """
    doi = _normalized_doi(doi)
    if not doi:
        raise SourceError("A valid DOI is required for open-access lookup.", "invalid_request")
    attempts, locations = [], []
    content = {}
    try:
        data = _request_json("openalex", "/works/doi:" + parse.quote(doi, safe="/"))
        if not any(key in data for key in ("id", "doi", "open_access", "best_oa_location")):
            raise SourceError("OpenAlex response lacks a work record.")
        _verify_doi_identity(data, doi, "openalex")
        from .openalex_content import formats
        content = formats(data)
        locations = _openalex_locations(data)
        attempts.append(_attempt("openalex", locations))
    except SourceError as exc:
        attempts.append(_failed_attempt("openalex", exc))
    if _has_reviewed_location(locations):
        return {"locations": locations, "attempts": attempts, **({"openalex_content": content} if content else {})}
    email = os.environ.get("UNPAYWALL_EMAIL", "").strip()
    if not email:
        attempts.append({"provider": "unpaywall", "status": "not_configured",
                         "message": "Optional Unpaywall DOI lookup requires UNPAYWALL_EMAIL."})
        return {"locations": locations, "attempts": attempts, **({"openalex_content": content} if content else {})}
    if (len(email) > 254 or any(ord(c) < 33 or ord(c) == 127 for c in email)
            or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)):
        attempts.append({"provider": "unpaywall", "status": "invalid_configuration",
                         "message": "Unpaywall contact email configuration is invalid."})
        return {"locations": locations, "attempts": attempts, **({"openalex_content": content} if content else {})}
    try:
        data = _request_json("unpaywall", "/v2/" + parse.quote(doi, safe="/"), {"email": email})
        if not any(key in data for key in ("doi", "is_oa", "best_oa_location", "oa_locations")):
            raise SourceError("Unpaywall response lacks a DOI record.")
        _verify_doi_identity(data, doi, "unpaywall")
        copies = [data.get("best_oa_location")]
        if isinstance(data.get("oa_locations"), list):
            copies.extend(data["oa_locations"][:100])
        supplemental = _locations(copies, "unpaywall")
        attempts.append(_attempt("unpaywall", supplemental))
        locations = _prioritized_locations([*locations, *supplemental])
    except SourceError as exc:
        attempts.append(_failed_attempt("unpaywall", exc))
    return {"locations": locations, "attempts": attempts, **({"openalex_content": content} if content else {})}
