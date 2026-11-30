"""Bounded access to OpenAlex-hosted OA copies; access evidence is kept separate from discovery."""

import gzip
import hashlib
import io
import os
import re
import xml.etree.ElementTree as ET
from urllib import error, parse, request
from http.client import HTTPException

from .scholarly_sources import SourceError, _NoRedirect, _http_failure

LIMIT = 20 * 1024 * 1024


def formats(work):
    wid = str(work.get("openalex_id") or work.get("id") or "").rsplit("/", 1)[-1]
    available = work.get("has_content") or {}
    urls = work.get("content_urls") or {}
    if (
        not re.fullmatch(r"W[0-9]+", wid)
        or not isinstance(available, dict)
        or not isinstance(urls, dict)
    ):
        return {}
    choices = {}
    for field, ext in (("grobid_xml", "grobid-xml"), ("pdf", "pdf")):
        url = f"https://content.openalex.org/works/{wid}.{ext}"
        if available.get(field) is True or urls.get(field) == url:
            choices[ext] = url
    return choices


def download(url):
    if not re.fullmatch(
        r"https://content\.openalex\.org/works/W\d+\.(?:pdf|grobid-xml)", url
    ):
        raise SourceError("Invalid OpenAlex content endpoint")
    key = os.getenv("OPENALEX_API_KEY")
    if not key:
        raise SourceError("OpenAlex content requires an API key", "auth_required")
    try:
        from .provider_health import outbound
        outbound()
        with request.build_opener(_NoRedirect).open(
            url + "?" + parse.urlencode({"api_key": key}), timeout=20
        ) as reply:
            raw = reply.read(LIMIT + 1)
        if len(raw) <= LIMIT and raw.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise SourceError("OpenAlex content exceeds limit")
        return raw
    except error.HTTPError as exc:
        exc.close()
        raise _http_failure("openalex", exc.code) from None
    except (OSError, HTTPException, EOFError):
        raise SourceError(
            "OpenAlex content transfer failed", "connection_error"
        ) from None


def parse_tei(paper, folder, url, raw):
    from .paper_access import _has_body_beyond_abstract, _identity_matches

    text = raw.decode("utf-8-sig")
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise SourceError("Unexpected document declaration")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise SourceError("Unparseable TEI body") from exc

    def line(node):
        return " ".join(" ".join(node.itertext()).split()) if node is not None else ""

    header = root.find("{*}teiHeader")
    body = root.find("./{*}text/{*}body")
    if header is None or body is None:
        raise SourceError("Missing TEI header or body")
    title = line(header.find(".//{*}titleStmt/{*}title"))
    doi = header.findtext(".//{*}sourceDesc//{*}idno[@type='DOI']")
    if not _identity_matches(paper, dict(title=title, doi=doi)):
        raise SourceError("TEI identity mismatch", "identity_mismatch")
    paragraphs = [line(n) for n in body.iter() if n.tag.split("}")[-1] in {"head", "p"}]
    sections = [line(n) for n in body.findall(".//{*}head")]
    tables = []
    for table in body.findall(".//{*}table"):
        rows = [
            [line(cell) for cell in row.findall("{*}cell")]
            for row in table.findall("{*}row")
        ]
        if (
            len(rows) >= 2
            and len(rows[0]) >= 2
            and all(len(r) == len(rows[0]) for r in rows)
        ):
            tables.append(rows)
    body_text = "\n".join(paragraphs)
    if not _has_body_beyond_abstract(paper, body_text):
        raise SourceError("No usable TEI body beyond abstract")
    for i, rows in enumerate(tables, 1):
        body_text += f"\n[TEI table {i}]\n" + "\n".join(" | ".join(r) for r in rows)
    path = folder / "paper.tei.xml"
    path.write_bytes(raw)
    return dict(
        text=body_text,
        public=True,
        acquired_url=url,
        raw_path=str(path),
        raw_sha256=hashlib.sha256(raw).hexdigest(),
        parsed_sections=sections,
        available_tables=tables,
        parser_version="tei-1",
        table_quality="extracted_unverified",
    )
