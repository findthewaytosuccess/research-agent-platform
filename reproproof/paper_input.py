"""Resolve explicit paper identifiers and preserve PDF page/line provenance."""
import hashlib
import io
from http.client import HTTPException
import json
from pathlib import Path
import re
from urllib import request, error, parse
from .papers import parse_arxiv, parse_crossref, _read_url, _read_body, NoRedirect, PaperError

MAX_PDF = 12 * 1024 * 1024
ARXIV_ID = r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?"


def extract_references(question):
    matcher = re.compile(
        r"(?:https?://(?:www\.)?arxiv\.org/(?:abs|pdf|html)/|arxiv\s*:\s*|10\.48550/arxiv\.)"
        r"(?P<arxiv>" + ARXIV_ID + r")|(?P<library>library:lib_[a-f0-9]{24})|(?P<doi>10\.\d{4,9}/[-A-Z0-9._;()/:+]+)", re.I)
    refs = []
    for match in matcher.finditer(question):
        if match["library"]:
            ref=match["library"].lower()
        elif match["arxiv"]:
            ref = "arxiv:" + match["arxiv"]
        else:
            doi = match["doi"].rstrip(".,;:")
            while doi.endswith(")") and doi.count("(") < doi.count(")"):
                doi = doi[:-1]
            # A DOI URL identifying arXiv should use its full-text acquisition path.
            prefix = "10.48550/arxiv."
            ref = ("arxiv:" + doi[len(prefix):] if doi.lower().startswith(prefix) else "doi:" + doi)
        if ref not in refs:
            refs.append(ref)
    return refs[:4]


def _pdf(url):
    parsed = parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "arxiv.org" or not re.fullmatch(r"/pdf/" + ARXIV_ID, parsed.path) or parsed.query or parsed.fragment:
        raise PaperError("Only an explicitly resolved public arXiv PDF is permitted")
    return _read_pdf_bytes(url)


def _read_pdf_bytes(url):
    """Callers supply a canonical URL from a registered public repository."""
    req = request.Request(url, headers={"User-Agent": "ReproProof-reproduction/0.5", "Accept": "application/pdf"})
    try:
        from .provider_health import outbound
        outbound()
        with request.build_opener(NoRedirect).open(req, timeout=25) as response:
            raw = _read_body(response, MAX_PDF)
    except error.HTTPError as exc:
        code = exc.code
        exc.close()
        status = {401: "auth_required", 403: "access_denied", 404: "not_found", 429: "rate_limited"}.get(code, "access_failed")
        raise PaperError(f"Paper PDF returned HTTP {code}; no login or redirect followed", status, code) from None
    except (OSError, HTTPException):
        raise PaperError("Paper PDF request failed", "connection_error") from None
    if not raw.startswith(b"%PDF-"):
        raise PaperError("Paper response is not a PDF", "invalid_response")
    return raw


def _extract_pdf_text(raw):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted or len(reader.pages) > 200:
        raise PaperError("Use an unencrypted PDF of at most 200 pages")
    lines, pages, mapping = [], [], []
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        pages.append({"page": number, "text": text})
        for n, body in enumerate(text.splitlines(), 1):
            if body.strip():
                label = f"P{number}:L{n}"
                lines.append(f"[{label}] {body}")
                mapping.append({"line": len(lines), "page": number, "page_line": n, "label": label})
    result = "\n".join(lines)
    if not result.strip() or len(result.encode()) > 2 * 1024 * 1024:
        raise PaperError("PDF text is empty/scanned or exceeds the 2 MiB text budget")
    return result, pages, mapping


def pdf_text(raw):
    """Malformed, scanned or unavailable PDFs are acquisition failures, not text."""
    if not isinstance(raw, bytes) or len(raw) > MAX_PDF or not raw.startswith(b"%PDF-"):
        raise PaperError("Input is not a PDF within the 12 MiB acquisition budget", "invalid_response")
    try:
        return _extract_pdf_text(raw)
    except ImportError:
        raise PaperError("PDF extraction requires the optional pypdf dependency", "not_configured") from None
    except PaperError:
        raise
    except Exception:
        # Parsers raise several exception families on malformed PDF objects.
        # Keep file contents and parser-internal paths out of error reports.
        raise PaperError("PDF could not be parsed into readable text", "invalid_response") from None


def resolve_reference(reference, dest, network=True, *, for_library=False):
    """No guessing by title: explicit arXiv, DOI or a supplied local document."""
    if not isinstance(reference, str) or not reference.strip() or len(reference) > 1000:
        raise ValueError("paper reference must be bounded nonempty text")
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    refs = extract_references(reference)
    if not refs and re.fullmatch(ARXIV_ID, reference.strip(), re.I):
        refs = ["arxiv:" + reference.strip()]
    if refs and refs[0].startswith("arxiv:"):
        if not network:
            raise PaperError("指定论文尚无本地快照；当前关闭联网，请提供本地论文。")
        identifier = refs[0].split(":", 1)[1]
        rows = parse_arxiv(_read_url("https://export.arxiv.org/api/query?" + parse.urlencode({"id_list": identifier})))
        if len(rows) != 1:
            raise PaperError("无法唯一定位arXiv论文")
        paper = rows[0]
        from .paper_access import _check_arxiv_metadata_identity, _check_pdf_content
        resolved = _check_arxiv_metadata_identity(identifier, paper)
        if for_library:
            # Discovery's acquisition path preserves the verified publication
            # record and its access options when a full copy cannot be read.
            from .papers import fetch_paper
            return fetch_paper(paper, dest)
        # Pin the version returned by metadata even for an unversioned request.
        url = "https://arxiv.org/pdf/" + resolved
        raw = _pdf(url)
        text, pages, mapping = pdf_text(raw)
        _check_pdf_content(paper, text, pages, mapping)
        (dest / "paper.pdf").write_bytes(raw)
        paper.update(text=text, pages=pages, line_map=mapping, access_level="fulltext",
                     public=paper.get("public") is not False, arxiv_id=resolved,
                     raw_path=str((dest / "paper.pdf").resolve()), acquired_url=url, fulltext_url=url,
                     raw_sha256=hashlib.sha256(raw).hexdigest(), version=None, license=None, requests=2, errors=[],
                     extraction_note="PDF primary identity verified; physical page/extracted line mapping retained; math glyphs may need visual verification",
                     acquisition={"status": "fulltext_acquired", "route": "arxiv_pdf", "verified_format": "pdf",
                                  "attempts": [{"provider": "arxiv", "status": "fulltext_acquired",
                                                "message": "Requested metadata and primary PDF identity verified."}],
                                  "reason": "Public PDF acquired and parsed; scientific claims remain unverified."})
    elif refs and refs[0].startswith("doi:"):
        if not network:
            raise PaperError("DOI需要联网解析，或请提供本地论文。")
        doi = refs[0].removeprefix("doi:")
        payload = json.loads(_read_url("https://api.crossref.org/works/" + parse.quote(doi, safe="")))
        rows = parse_crossref({"message": {"items": [payload["message"]]}})
        if not rows:
            raise PaperError("DOI未返回可识别论文")
        from .papers import fetch_paper, _doi
        if rows[0].get("doi") != _doi(doi):
            raise PaperError("DOI响应与指定论文不匹配", "identity_mismatch")
        paper = fetch_paper(rows[0], dest)
    else:
        path = Path(reference).expanduser()
        if not path.is_file():
            raise PaperError("请提供明确的arXiv链接/编号、DOI或本地论文文件；题名不足以确认复现对象。")
        if path.stat().st_size > MAX_PDF or path.suffix.lower() not in {".pdf", ".md", ".txt", ".csv"}:
            raise PaperError("本地资料需为12MiB以内的PDF/UTF-8文本。")
        raw = path.read_bytes()
        if len(raw) > MAX_PDF:
            raise PaperError("本地资料超出大小预算。")
        digest = hashlib.sha256(raw).hexdigest()
        frozen = dest / ("input-source" + path.suffix.lower())
        frozen.write_bytes(raw)
        if path.suffix.lower() == ".pdf":
            text, pages, mapping = pdf_text(raw)
        else:
            text = raw.decode("utf-8-sig")
            pages, mapping = [], []
        paper = {"id": "local-" + digest[:24], "title": path.stem, "authors": [], "year": None,
                 "doi": "", "url": "", "provider": "local_file", "access_level": "fulltext",
                 "text": text, "pages": pages, "line_map": mapping, "public": False,
                 "raw_path": str(frozen.resolve()), "raw_sha256": digest,
                 "metadata_origin": "local_document", "license": None}
    text = paper.get("text", "")
    paper["content_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    paper["text_path"] = str((dest / "source.txt").resolve())
    (dest / "source.txt").write_text(text, encoding="utf-8")
    (dest / "metadata.json").write_text(json.dumps({k: v for k, v in paper.items() if k not in {"text", "pages"}}, ensure_ascii=False, indent=2), encoding="utf-8")
    return paper
