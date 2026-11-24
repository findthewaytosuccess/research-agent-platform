"""Persistent literature organization without promoting availability into truth.

Publication identifiers, local document identity, reading notes and source
provenance are stored separately. Ingest never executes or fetches source text.
"""
from contextlib import closing
from datetime import datetime, timezone
import csv
import hashlib
import html
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata
from urllib.parse import urlsplit
import uuid


from . import library_folders

SCHEMA_VERSION = 1
MAX_BATCH = 100
MAX_TEXT_BYTES = 12 * 1024 * 1024
MAX_BATCH_BYTES = 24 * 1024 * 1024
MAX_NOTES = 20000
ACCESS = {"metadata": 0, "abstract": 1, "fulltext": 2}
READING = {"unread", "reading", "reviewed"}
ID = re.compile(r"lib_[a-f0-9]{24}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
_SELECTED_BODY_FIELDS = (
    "access_level", "local_text_path", "content_sha256", "provider", "url", "public",
    "license", "version", "acquisition", "raw_path", "raw_sha256", "acquired_url",
    "parsed_sections", "available_tables", "parser_version", "table_quality",
)
KNOWN_FIELDS = {
    "id", "title", "authors", "year", "doi", "url", "provider", "abstract", "fulltext_url",
    "access_level", "license", "arxiv_id", "pmcid", "is_open_access", "discovery_url", "retrieved_at",
    "text", "raw_path", "raw_sha256", "text_path", "local_text_path", "content_sha256", "errors",
    "requests", "fetched_at", "acquired_url", "extraction_note", "metadata_origin", "local_source_path",
    "tags", "notes", "reading_status", "collection", "collections", "provenance", "page_map",
    "publication_metadata_verified", "created_at", "updated_at",
    "public", "pages", "line_map",
    "openalex_id", "oa_locations", "oa_status", "version", "venue", "cited_by_count",
    "acquisition", "access_options", "identity_conflict", "has_content", "content_urls",
    "parsed_sections", "available_tables", "parser_version", "table_quality",
}


class LibraryError(ValueError):
    """Invalid library data or an ambiguous identity collision."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _text(value, label, maximum, *, optional=False):
    if value is None and optional:
        return None
    if not isinstance(value, str) or "\x00" in value or len(value) > maximum:
        raise LibraryError(f"{label} must be bounded text")
    value = value.strip()
    if not value and not optional:
        raise LibraryError(label + " must not be empty")
    return value or None if optional else value


def _collection(value):
    return _text(value, "collection", 120)


def _tags(value):
    if not isinstance(value, list) or len(value) > 30:
        raise LibraryError("tags must be an array with at most 30 entries")
    return list(dict.fromkeys(_text(v, "tag", 80) for v in value))


def _doi(value):
    value = _text(value, "doi", 512, optional=True)
    if not value:
        return None
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value, flags=re.I).lower()
    if not re.fullmatch(r"10\.[0-9]{4,9}/[^\s<>]+", value):
        raise LibraryError("invalid DOI")
    return value


def _arxiv(value):
    value = _text(value, "arxiv_id", 200, optional=True)
    if not value:
        return None
    value = re.sub(r"^(?:https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/|arxiv:)", "", value, flags=re.I)
    value = re.sub(r"\.pdf$", "", value, flags=re.I)
    if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[A-Za-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?", value):
        raise LibraryError("invalid arXiv identifier")
    return re.sub(r"v\d+$", "", value)


def _pmcid(value):
    value = _text(value, "pmcid", 100, optional=True)
    if value and not re.fullmatch(r"PMC\d+", value, re.I):
        raise LibraryError("invalid PMC identifier")
    return value.upper() if value else None


def _identity_conflict(previous, incoming):
    """A match on one identifier never overrides another known identifier."""
    from .papers import _publication_identifiers

    for field, normalize in (("doi", _doi), ("arxiv_id", _arxiv), ("pmcid", _pmcid)):
        left, right = normalize(previous.get(field)), normalize(incoming.get(field))
        if left and right and left.casefold() != right.casefold():
            # Reuse discovery's narrowly validated arXiv DOI vN equivalence.
            # This comparison never rewrites a stored DOI or selected copy.
            if field == "doi" and _publication_identifiers({"doi": left}) == _publication_identifiers({"doi": right}):
                continue
            return True
    return False


def _discovery_history(paper, provider):
    """Retain bounded source identities, never import their body assertions."""
    entries = paper.get("provenance", [])
    if not isinstance(entries, list) or len(entries) > 100:
        raise LibraryError("discovery provenance must be a bounded list")
    result = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise LibraryError("discovery provenance entries must be objects")
        source = {"provider": _text(entry.get("provider") or provider, "source provider", 100),
                  "source_id": _text(entry.get("source_id") or entry.get("id"), "source id", 600, optional=True),
                  "url": _url(entry.get("url")), "access_level": "metadata", "identity_conflict": True}
        for field, normalize in (("doi", _doi), ("arxiv_id", _arxiv), ("pmcid", _pmcid)):
            value = normalize(entry.get(field))
            if value:
                # Matching uses the base arXiv ID; source history retains the
                # validated original version label rather than erasing it.
                source[field] = entry[field].strip() if field == "arxiv_id" else value
        if any(source.get(key) for key in ("source_id", "url", "doi", "arxiv_id", "pmcid")) and source not in result:
            result.append(source)
    return result


def _url(value):
    value = _text(value, "url", 4096, optional=True)
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise LibraryError("publication URL must be HTTP(S) without embedded credentials")
    return value


def _title_key(title):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", title).casefold()))


def _identity_id(identity):
    return "lib_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def _identifier(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise LibraryError("invalid library paper ID")
    return value


def _resource_details(paper, level):
    """Validate additive discovery/acquisition metadata before JSON persistence."""
    from .scholarly_sources import _safe_location_url

    result = {}
    if "identity_conflict" in paper:
        if type(paper["identity_conflict"]) is not bool:
            raise LibraryError("identity_conflict must be boolean")
        result["identity_conflict"] = paper["identity_conflict"]
    if "pmcid" in paper:
        # Already an accepted input field; retain it in optional JSON, without
        # changing schema-v1 columns or inferring identity from arbitrary URLs.
        result["pmcid"] = _pmcid(paper["pmcid"])
    for key, maximum in (("openalex_id", 200), ("oa_status", 100), ("version", 100), ("venue", 500)):
        if key in paper:
            result[key] = _text(paper[key], key, maximum, optional=True)
    if "has_content" in paper or "content_urls" in paper:
        from .openalex_content import formats
        approved = formats(paper)
        result["has_content"] = {"grobid_xml": "grobid-xml" in approved, "pdf": "pdf" in approved}
    if level == "fulltext" and paper.get("parser_version") == "tei-1":
        # The registered TEI retains every cell; the library stores a bounded catalog view.
        sections = paper.get("parsed_sections") or []
        tables = paper.get("available_tables") or []
        if not isinstance(sections, list) or not isinstance(tables, list):
            raise LibraryError("Invalid TEI section or table index")
        result.update(parser_version="tei-1", table_quality="extracted_unverified",
                      parsed_sections=[_text(s,"section",2000,optional=True) for s in sections[:128]],
                      available_tables=[[[str(cell)[:500] for cell in row[:32]] for row in table[:100]
                                         if isinstance(row,list)] for table in tables[:16] if isinstance(table,list)])
    if level != "fulltext" and "version" in result:
        # Candidate versions remain in oa_locations; this field describes only
        # the selected body, never an unacquired publisher manifestation.
        result["version"] = None
    for key in ("raw_path", "raw_sha256", "acquired_url"):
        if key not in paper:
            continue
        value = paper[key]
        if key == "raw_path" and isinstance(value, Path):
            value = str(value)
        value = _text(value, key, 4096 if key != "raw_sha256" else 64, optional=True)
        if key == "raw_sha256" and value and not SHA.fullmatch(value):
            raise LibraryError("raw_sha256 must be a SHA-256 hexadecimal digest")
        if key == "acquired_url" and value:
            value = _safe_location_url(value)
            if not value:
                raise LibraryError("acquired_url requires a public HTTPS URL without credentials")
        result[key] = value if level == "fulltext" else None
    if "cited_by_count" in paper:
        count = paper["cited_by_count"]
        if count is not None and (type(count) is not int or not 0 <= count < 2 ** 63):
            raise LibraryError("cited_by_count must be a nonnegative integer or null")
        result["cited_by_count"] = count
    for key, allowed, maximum in (
            ("oa_locations", {"url", "format", "provider", "version", "license"}, 20),
            ("access_options", {"url", "label", "kind", "requires_auth"}, 24)):
        if key not in paper:
            continue
        items = paper[key]
        if not isinstance(items, list) or len(items) > maximum:
            raise LibraryError(key + " must be a bounded list")
        normalized = []
        for item in items:
            if not isinstance(item, dict) or set(item) - allowed:
                raise LibraryError("unsupported " + key + " fields")
            url = _safe_location_url(item.get("url"))
            if not url:
                raise LibraryError(key + " requires a public HTTPS URL without credentials")
            value = {"url": url}
            for field in allowed - {"url", "requires_auth"}:
                if field in item:
                    value[field] = _text(item[field], field, 500 if field == "license" else 200, optional=True)
            if key == "access_options":
                if type(item.get("requires_auth")) is not bool:
                    raise LibraryError("requires_auth must be boolean")
                value["requires_auth"] = item["requires_auth"]
            normalized.append(value)
        result[key] = normalized
    if "acquisition" in paper:
        acquisition = paper["acquisition"]
        if (not isinstance(acquisition, dict)
                or set(acquisition) - {"status", "route", "attempts", "verified_format", "reason"}):
            raise LibraryError("unsupported acquisition fields")
        status = acquisition.get("status")
        if not isinstance(status, str) or status not in {"fulltext_acquired", "abstract_only", "metadata_only", "access_failed"}:
            raise LibraryError("invalid acquisition status")
        if status == "fulltext_acquired" and level != "fulltext":
            raise LibraryError("fulltext acquisition requires fulltext evidence")
        if level == "fulltext" and status != "fulltext_acquired":
            raise LibraryError("fulltext evidence conflicts with the acquisition status")
        normalized = {"status": status}
        for field in ("route", "verified_format", "reason"):
            if field in acquisition:
                normalized[field] = _text(acquisition[field], field, 2000, optional=True)
        attempts = acquisition.get("attempts", [])
        if not isinstance(attempts, list) or len(attempts) > 40:
            raise LibraryError("acquisition attempts must be a bounded list")
        normalized["attempts"] = []
        for attempt in attempts:
            if (not isinstance(attempt, dict)
                    or set(attempt) - {"provider", "status", "message", "http_status"}):
                raise LibraryError("unsupported acquisition attempt fields")
            item = {key: _text(attempt.get(key), key, 2000) for key in ("provider", "status", "message")}
            if "http_status" in attempt:
                code = attempt["http_status"]
                if type(code) is not int or not 100 <= code <= 599:
                    raise LibraryError("invalid HTTP status")
                item["http_status"] = code
            normalized["attempts"].append(item)
        result["acquisition"] = normalized
    return result


def _normalize(paper):
    if not isinstance(paper, dict) or set(paper) - KNOWN_FIELDS:
        raise LibraryError("paper must contain only supported literature fields")
    title = _text(paper.get("title"), "title", 2000)
    provider = _text(paper.get("provider") or "user_supplied", "provider", 100)
    local = provider in {"local_file", "local_document"} or paper.get("metadata_origin") == "local_document"
    origin = "local_document" if local else "publication_metadata"
    public = paper.get("public", provider in {"arxiv", "europepmc", "crossref", "openalex"} and not local)
    if type(public) is not bool:
        raise LibraryError("public must be boolean")
    authors = paper.get("authors") or []
    if not isinstance(authors, list) or len(authors) > 500:
        raise LibraryError("authors must be an array with at most 500 names")
    authors = [_text(a, "author", 500) for a in authors]
    year = paper.get("year")
    if year is not None and (type(year) is not int or not 1000 <= year <= 9999):
        raise LibraryError("year must be a four-digit integer or null")
    doi, arxiv = _doi(paper.get("doi")), _arxiv(paper.get("arxiv_id"))
    url = _url(paper.get("url"))
    abstract = _text(paper.get("abstract") or "", "abstract", 100000, optional=True) or ""
    level = paper.get("access_level", "metadata")
    if not isinstance(level, str) or level not in ACCESS:
        raise LibraryError("access_level must be metadata, abstract or fulltext")
    source_text = paper.get("text")
    if source_text is not None and (not isinstance(source_text, str) or "\x00" in source_text or len(source_text.encode("utf-8")) > MAX_TEXT_BYTES):
        raise LibraryError("text exceeds the 12 MiB document limit or is not text")
    digest = paper.get("content_sha256")
    if digest is not None and (not isinstance(digest, str) or not SHA.fullmatch(digest)):
        raise LibraryError("content_sha256 must be a SHA-256 hexadecimal digest")
    if source_text is not None:
        actual = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        if digest and digest != actual:
            raise LibraryError("content_sha256 does not match supplied text")
        digest = actual
    path = paper.get("local_text_path") or paper.get("text_path")
    path = _text(str(path) if isinstance(path, Path) else path, "local_text_path", 4096, optional=True)
    # An acquisition label needs actual text/abstract or an explicit source path;
    # a bare title cannot acquire stronger evidence just by changing a label.
    if level == "abstract" and not abstract and not (source_text or path):
        level = "metadata"
    if level == "fulltext" and not (source_text or path):
        level = "abstract" if abstract else "metadata"
    if level == "abstract" and source_text is None and abstract and not path:
        digest = hashlib.sha256(abstract.encode("utf-8")).hexdigest()
    license_value = _text(paper.get("license"), "license", 10000, optional=True)
    if level != "fulltext":
        license_value = None
    source_id = _text(paper.get("id"), "source id", 600, optional=True)
    tags = _tags(paper.get("tags", []))
    notes = _text(paper.get("notes", ""), "notes", MAX_NOTES, optional=True) or ""
    reading = paper.get("reading_status", "unread")
    if not isinstance(reading, str) or reading not in READING:
        raise LibraryError("invalid reading status")
    resources = _resource_details(paper, level)
    provenance = {"provider": provider, "source_id": source_id, "url": url, "access_level": level,
                  "content_sha256": digest, "local_text_path": path, "license": license_value, "public": public,
                  "original_source_path": _text(paper.get("local_source_path") or resources.get("raw_path"), "source path", 4096, optional=True),
                  "fetched_at": _text(paper.get("fetched_at") or paper.get("retrieved_at"), "acquisition time", 100, optional=True)}
    record = {"title": title, "authors": authors, "year": year, "doi": doi, "arxiv_id": arxiv,
              "url": url, "provider": provider, "access_level": level, "license": license_value,
              "abstract": abstract, "local_text_path": path, "content_sha256": digest,
              "metadata_origin": origin, "publication_metadata_verified": False, "public": public,
              "tags": tags, "notes": notes, "reading_status": reading, "provenance": [provenance]}
    record.update(resources)
    if "identity_conflict" in resources:
        provenance["identity_conflict"] = resources["identity_conflict"]
        if resources["identity_conflict"]:
            record["provenance"].extend(_discovery_history(paper, provider))
            if len(record["provenance"]) > 100:
                raise LibraryError("paper provenance exceeds 100 entries")
    if resources.get("acquisition"):
        provenance["acquisition"] = resources["acquisition"]
    if resources.get("version"):
        provenance["version"] = resources["version"]
    for field in ("raw_path", "raw_sha256", "acquired_url", "pmcid"):
        if resources.get(field):
            provenance[field] = resources[field]
    if doi:
        identity = "doi:" + doi
    elif arxiv:
        identity = "arxiv:" + arxiv
    elif not local and year is not None:
        identity = f"title:{_title_key(title)}:{year}"
    elif digest:
        identity = "content:" + digest
    elif source_id or url:
        identity = f"source:{provider}:{source_id or url}"
    else:
        # Do not collapse unknown-year records solely by display title.
        identity = "unidentified:" + uuid.uuid4().hex
    return record, identity


def _clear_unacquired_copy_metadata(record):
    """Normalize a non-fulltext view without changing evidence or its history.

    Old schema-v1 JSON may predate copy-field validation. Read projections use
    this only on decoded data; it never migrates or writes a stored row.
    """
    if record.get("access_level") != "fulltext":
        for field in ("version", "license", "raw_path", "raw_sha256", "acquired_url",
                      "fulltext_url", "pages", "line_map", "page_map", "extraction_note"):
            if field in record:
                record[field] = None
    return record


def _merge(previous, incoming):
    merged = dict(previous)
    rank_old, rank_new = ACCESS[previous["access_level"]], ACCESS[incoming["access_level"]]
    for field in ("doi", "arxiv_id", "pmcid", "authors", "year", "abstract"):
        if not merged.get(field) and incoming.get(field):
            merged[field] = incoming[field]
    if rank_new > rank_old or rank_new == rank_old and incoming.get("local_text_path") and not previous.get("local_text_path"):
        # Source, digest, availability and copy metadata form one selection.
        # Missing metadata on the winning body stays unknown; borrowing it from
        # another manifestation would mislabel this exact text and its license.
        for field in _SELECTED_BODY_FIELDS:
            if field in incoming:
                merged[field] = incoming[field]
            else:
                merged.pop(field, None)
    if previous["metadata_origin"] == "local_document" and incoming["metadata_origin"] == "publication_metadata":
        merged["metadata_origin"] = "publication_metadata"
        merged["title"] = incoming["title"]
    merged["tags"] = list(dict.fromkeys(previous["tags"] + incoming["tags"]))[:30]
    # Re-ingestion never overwrites a researcher's reading decisions or notes.
    provenance = list(previous["provenance"])
    for entry in incoming["provenance"]:
        if entry not in provenance:
            provenance.append(entry)
    if len(provenance) > 100:
        raise LibraryError("paper provenance exceeds 100 entries")
    merged["provenance"] = provenance
    if "identity_conflict" in incoming:
        # Later metadata cannot silently clear an unresolved discovery warning.
        merged["identity_conflict"] = bool(previous.get("identity_conflict") or incoming["identity_conflict"])
    for field in ("openalex_id", "oa_status", "venue", "cited_by_count", "has_content"):
        if merged.get(field) is None and field in incoming:
            merged[field] = incoming[field]
    for field, maximum in (("oa_locations", 20), ("access_options", 24)):
        entries = {v["url"]: v for v in previous.get(field, []) + incoming.get(field, [])}
        if entries:
            merged[field] = list(entries.values())[:maximum]
    return _clear_unacquired_copy_metadata(merged)


class LiteratureLibrary:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS papers(
                    id TEXT PRIMARY KEY, title_key TEXT NOT NULL, year INTEGER,
                    doi TEXT, arxiv_id TEXT, data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS papers_title_year ON papers(title_key,year);
                CREATE UNIQUE INDEX IF NOT EXISTS papers_doi ON papers(doi) WHERE doi IS NOT NULL;
                CREATE UNIQUE INDEX IF NOT EXISTS papers_arxiv ON papers(arxiv_id) WHERE arxiv_id IS NOT NULL;
                CREATE TABLE IF NOT EXISTS identities(identity TEXT PRIMARY KEY, paper_id TEXT NOT NULL REFERENCES papers(id));
                CREATE TABLE IF NOT EXISTS collections(paper_id TEXT NOT NULL REFERENCES papers(id), name TEXT NOT NULL,
                    PRIMARY KEY(paper_id,name));
            """)
            version = db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
            if version and int(version[0]) != SCHEMA_VERSION:
                raise LibraryError("unsupported library schema; preserve it and use a new database")
            db.execute("INSERT OR IGNORE INTO settings VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
            library_folders.initialize(db)
        self.folders = library_folders.FolderCatalog(self._connect)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def close(self):
        """Connections are scoped per operation; this is a context-manager convenience."""

    @staticmethod
    def _record(db, row):
        value = _clear_unacquired_copy_metadata(json.loads(row["data_json"]))
        collections = [r[0] for r in db.execute("SELECT name FROM collections WHERE paper_id=? ORDER BY name", (row["id"],))]
        return {**value, "public": value.get("public", False), "text_path": value.get("local_text_path"), "id": row["id"], "collections": collections, "collection": collections[0] if collections else None,
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def ingest(self, papers: list, collection="默认文库", *, folder_id=None):
        collection = _collection(collection)
        if not isinstance(papers, list) or len(papers) > MAX_BATCH:
            raise LibraryError("ingest accepts at most 100 papers")
        try:
            raw_size = len(json.dumps(papers, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        except (TypeError, ValueError) as exc:
            raise LibraryError("papers must be bounded JSON data") from exc
        if raw_size > MAX_BATCH_BYTES:
            raise LibraryError("literature batch exceeds 24 MiB")
        prepared = [_normalize(p) for p in papers]
        # Freeze supplied text when no owned downloadable snapshot was supplied.
        # Paths are derived only from a checked digest, never from a paper title.
        for paper, (record, _) in zip(papers, prepared):
            snapshot_text = paper.get("text") or (record["abstract"] if record["access_level"] == "abstract" else "")
            if snapshot_text and not record["local_text_path"]:
                snapshots = self.path.parent / (self.path.stem + "-sources")
                snapshots.mkdir(parents=True, exist_ok=True)
                snapshot = snapshots / (record["content_sha256"] + ".txt")
                if not snapshot.exists():
                    with snapshot.open("x", encoding="utf-8", newline="\n") as handle:
                        handle.write(snapshot_text)
                elif hashlib.sha256(snapshot.read_bytes()).hexdigest() != record["content_sha256"]:
                    raise LibraryError("stored source snapshot hash differs; preserve and inspect it")
                record["local_text_path"] = str(snapshot)
                record["provenance"][0]["local_text_path"] = str(snapshot)
        result = {"added": 0, "updated": 0, "unchanged": 0, "paper_ids": [], "collection": collection,
                  "database": str(self.path)}
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if folder_id is not None:
                collection = result["collection"] = library_folders.folder(db, folder_id)["path"]
            for incoming, identity in prepared:
                matches = {}
                for column in ("doi", "arxiv_id"):
                    if incoming[column]:
                        row = db.execute(f"SELECT * FROM papers WHERE {column}=?", (incoming[column],)).fetchone()
                        if row:
                            matches[row["id"]] = row
                row = db.execute("SELECT p.* FROM papers p JOIN identities i ON i.paper_id=p.id WHERE i.identity=?", (identity,)).fetchone()
                if row:
                    matches[row["id"]] = row
                if len(matches) > 1:
                    raise LibraryError("conflicting DOI/arXiv identities; manual resolution is required")
                existing = next(iter(matches.values()), None)
                if existing is None and incoming["metadata_origin"] != "local_document" and incoming["year"] is not None:
                    weak = db.execute("SELECT * FROM papers WHERE title_key=? AND year=?", (_title_key(incoming["title"]), incoming["year"])).fetchall()
                    compatible = [r for r in weak if not _identity_conflict(json.loads(r["data_json"]), incoming)]
                    if len(compatible) == 1:
                        existing = compatible[0]
                stamp = _now()
                if existing:
                    old = json.loads(existing["data_json"])
                    if _identity_conflict(old, incoming):
                        raise LibraryError("conflicting publication identifiers; manual resolution is required")
                    merged = _merge(old, incoming)
                    pid = existing["id"]
                    has_collection = db.execute("SELECT 1 FROM collections WHERE paper_id=? AND name=?", (pid, collection)).fetchone()
                    changed = merged != old or not has_collection
                    result["updated" if changed else "unchanged"] += 1
                    if changed:
                        db.execute("UPDATE papers SET title_key=?,year=?,doi=?,arxiv_id=?,data_json=?,updated_at=? WHERE id=?",
                                   (_title_key(merged["title"]), merged["year"], merged["doi"], merged["arxiv_id"],
                                    json.dumps(merged, ensure_ascii=False, allow_nan=False), stamp, pid))
                else:
                    pid = _identity_id(identity)
                    db.execute("INSERT INTO papers VALUES(?,?,?,?,?,?,?,?)", (pid, _title_key(incoming["title"]), incoming["year"],
                               incoming["doi"], incoming["arxiv_id"], json.dumps(incoming, ensure_ascii=False), stamp, stamp))
                    result["added"] += 1
                db.execute("INSERT OR IGNORE INTO identities VALUES(?,?)", (identity, pid))
                db.execute("INSERT OR IGNORE INTO collections VALUES(?,?)", (pid, collection))
                if pid not in result["paper_ids"]:
                    result["paper_ids"].append(pid)
        result["records"] = [self.get(pid) for pid in result["paper_ids"]]
        return result

    def list(self, collection=None, query="", tag=None, *, folder_id=None, unfiled=False):
        return self._list_scope(collection, query, tag, folder_id, unfiled)[1]

    def _list_scope(self, collection, query, tag, folder_id, unfiled):
        if sum((collection is not None, folder_id is not None, unfiled)) > 1:
            raise LibraryError("请选择单一的文库范围。")
        if collection is not None:
            collection = _collection(collection)
        query = _text(query, "query", 600, optional=True) or ""
        if tag is not None:
            tag = _text(tag, "tag", 80)
        sql, params = "SELECT p.* FROM papers p", []
        if collection is not None:
            sql += " JOIN collections c ON c.paper_id=p.id WHERE c.name=?"
            params.append(collection)
        elif folder_id is not None:
            sql = library_folders.TREE + sql + """ WHERE p.id IN (
                SELECT c.paper_id FROM collections c JOIN subtree s ON c.name=s.path)"""
            params.append(folder_id)
        elif unfiled:
            sql += " WHERE NOT EXISTS(SELECT 1 FROM collections c WHERE c.paper_id=p.id)"
        sql += " ORDER BY p.updated_at DESC,p.id"
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            if folder_id is not None:
                collection = library_folders.folder(db, folder_id)["path"]
            records = [self._record(db, row) for row in db.execute(sql, params)]
        if query:
            wanted = query.casefold()
            records = [r for r in records if wanted in " ".join([r["title"], r["abstract"], r["doi"] or "", r["arxiv_id"] or "", *r["authors"], *r["tags"]]).casefold()]
        if tag is not None:
            records = [r for r in records if tag in r["tags"]]
        return collection, records

    def get(self, paper_id):
        _identifier(paper_id)
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
            return self._record(db, row) if row else None

    def attach_pdf(self, paper_id, raw):
        """Bind a user-supplied PDF to an existing publication after checking its identity."""
        from .paper_access import _check_pdf_content
        from .paper_input import pdf_text
        from .papers import PaperError

        _identifier(paper_id)
        try:
            text, pages, mapping = pdf_text(raw)
        except PaperError as exc:
            raise LibraryError("无法提取 PDF 正文，请使用带文字层的完整论文（最大 12 MiB）。") from exc
        digest = hashlib.sha256(raw).hexdigest()
        text_bytes = text.encode("utf-8")
        text_digest = hashlib.sha256(text_bytes).hexdigest()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
            if not row:
                raise LibraryError("文库条目不存在。")
            previous = json.loads(row["data_json"])
            if previous.get("identity_conflict"):
                raise LibraryError("该条目的出版标识存在冲突，请先核对题录。")
            if previous["access_level"] == "fulltext":
                if previous.get("raw_sha256") == digest:
                    self._read_fulltext(previous)
                    return self._record(db, row)
                raise LibraryError("该条目已有全文，已保留原件。")
            try:
                _check_pdf_content(previous, text, pages, mapping)
            except PaperError as exc:
                raise LibraryError("PDF 首页题名、出版标识或正文与题录无法核对，原记录已保留。") from exc

            root = self.path.parent / "private-uploads" / (self.path.stem + "-pdfs")
            folder = root / digest
            raw_path, text_path = folder / "original.pdf", folder / "source.txt"
            acquisition = {"status": "fulltext_acquired", "route": "user_supplied_pdf",
                           "verified_format": "pdf", "attempts": [],
                           "reason": "用户导入 PDF，已核对论文身份并提取逐页正文。文件仅在本机使用。"}
            incoming, _ = _normalize({
                "id": digest, "title": previous["title"], "provider": "user_supplied_pdf",
                "url": previous.get("url"), "public": False, "access_level": "fulltext",
                "raw_path": str(raw_path), "raw_sha256": digest, "text_path": str(text_path),
                "content_sha256": text_digest, "acquisition": acquisition,
            })
            merged = _merge(previous, incoming)
            if folder.exists():
                if (not raw_path.is_file() or not text_path.is_file() or
                        raw_path.read_bytes() != raw or text_path.read_bytes() != text_bytes):
                    raise LibraryError("已保存文件与校验记录不一致，请检查本机文库。")
            else:
                root.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=root) as tmp:
                    staged = Path(tmp) / "copy"
                    staged.mkdir()
                    (staged / raw_path.name).write_bytes(raw)
                    (staged / text_path.name).write_bytes(text_bytes)
                    staged.rename(folder)
            db.execute("UPDATE papers SET data_json=?,updated_at=? WHERE id=?",
                       (json.dumps(merged, ensure_ascii=False), _now(), paper_id))
            return self._record(db, db.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone())

    def download_fulltext(self, paper_id):
        """Return only the selected, hash-checked copy under this workspace."""
        record = self.get(paper_id)
        if not record or record["access_level"] != "fulltext":
            raise LibraryError("这条文献还没有取得全文。")
        return self._read_fulltext(record)

    def _read_fulltext(self, record):
        raw_path = Path(record.get("raw_path") or "")
        is_pdf = raw_path.suffix.lower() == ".pdf" and bool(record.get("raw_sha256"))
        path = (raw_path if is_pdf else Path(record.get("local_text_path") or "")).resolve()
        if not path.is_relative_to(self.path.parent) or not path.is_file() or path.stat().st_size > MAX_TEXT_BYTES:
            raise LibraryError("本机全文文件不可用。")
        data = path.read_bytes()
        expected = record.get("raw_sha256" if is_pdf else "content_sha256")
        if not is_pdf and hashlib.sha256(data).hexdigest() != expected:
            # Legacy Windows snapshots sometimes applied text-mode LF translation.
            data = data.replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != expected or (is_pdf and not data.startswith(b"%PDF-")):
            raise LibraryError("全文文件与保存时的校验值不一致。")
        return record["title"], "pdf" if is_pdf else "txt", data

    def update(self, paper_id, *, tags=None, reading_status=None, notes=None, collection=None):
        _identifier(paper_id)
        changes = {}
        if tags is not None:
            changes["tags"] = _tags(tags)
        if reading_status is not None:
            if not isinstance(reading_status, str) or reading_status not in READING:
                raise LibraryError("invalid reading status")
            changes["reading_status"] = reading_status
        if notes is not None:
            changes["notes"] = _text(notes, "notes", MAX_NOTES, optional=True) or ""
        if collection is not None:
            collection = _collection(collection)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
            if row is None:
                raise LibraryError("paper not found")
            value = json.loads(row["data_json"])
            value.update(changes)
            db.execute("UPDATE papers SET data_json=?,updated_at=? WHERE id=?", (json.dumps(value, ensure_ascii=False), _now(), paper_id))
            if collection is not None:
                # Add membership, not an implicit move that loses previous projects.
                db.execute("INSERT OR IGNORE INTO collections VALUES(?,?)", (paper_id, collection))
        return self.get(paper_id)

    def export(self, dest: Path, collection=None, *, folder_id=None, unfiled=False):
        collection, records = self._list_scope(collection, "", None, folder_id, unfiled)
        folder = Path(dest).resolve() / ("library-export-" + uuid.uuid4().hex)
        folder.mkdir(parents=True, exist_ok=False)
        files = {"bibtex": folder / "references.bib", "markdown": folder / "evidence-matrix.md",
                 "csv": folder / "evidence-matrix.csv", "json": folder / "library.json"}
        exported = {"schema_version": SCHEMA_VERSION, "collection": collection, "records": records}
        if folder_id is not None:
            exported.update(folder_id=folder_id, include_subfolders=True)
        if unfiled:
            exported["unfiled"] = True
        files["json"].write_text(json.dumps(exported, ensure_ascii=False, indent=2), encoding="utf-8")
        files["bibtex"].write_text("\n\n".join(_bibtex(r) for r in records) + ("\n" if records else ""), encoding="utf-8")
        fields = ["id", "title", "authors", "year", "doi", "arxiv_id", "url", "access_level", "collections", "tags", "reading_status", "notes", "local_text_path", "content_sha256"]
        with files["csv"].open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for record in records:
                row = {k: "; ".join(record[k]) if isinstance(record[k], list) else "" if record[k] is None else str(record[k]) for k in fields}
                # CSV may be opened in Excel; notes/titles must not become formulas.
                writer.writerow({k: "'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v for k, v in row.items()})
        lines = ["# 文献证据矩阵", "", "本表记录资料可用级别和人工阅读状态，不证明论文结论或元数据已经独立验证。",
                 "本地文件标题可能只是显示名称；未给出的作者、年份和DOI保持未知。笔记是研究者注释，不是论文原文。", "",
                 "| 文献 | 年份 | 标识 | 可用证据 | 文库 | 标签 | 阅读状态 | 研究笔记 |",
                 "|---|---|---|---|---|---|---|---|"]
        for r in records:
            values = [r["title"], str(r["year"]) if r["year"] else "未知", r["doi"] or r["arxiv_id"] or "未提供",
                      r["access_level"], "; ".join(r["collections"]), "; ".join(r["tags"]), r["reading_status"], r["notes"] or "—"]
            lines.append("| " + " | ".join(_markdown(v) for v in values) + " |")
        lines += ["", "## 原始来源与定位", ""]
        for r in records:
            lines += ["### " + _markdown(r["title"]), "", f"- 文库ID：`{r['id']}`",
                      "- 论文URL：" + _markdown(r["url"] or "未知"),
                      "- 本地文本：" + _markdown(r["local_text_path"] or "未提供"),
                      "- 内容SHA-256：" + (r["content_sha256"] or "未提供"),
                      "- 元数据来源：" + r["metadata_origin"], ""]
        files["markdown"].write_text("\n".join(lines), encoding="utf-8")
        return {"export_dir": str(folder), "count": len(records), "collection": collection,
                **{name: str(path) for name, path in files.items()}}


def _bib_escape(value):
    mapping = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%", "&": r"\&",
               "#": r"\#", "_": r"\_", "$": r"\$", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(mapping.get(c, c) for c in str(value).replace("\n", " ").replace("\r", " "))


def _bibtex(record):
    fields = {"title": record["title"]}
    if record["authors"]:
        fields["author"] = " and ".join(record["authors"])
    for field in ("year", "doi", "url"):
        if record[field] is not None:
            fields[field] = record[field]
    if record["arxiv_id"]:
        fields.update(eprint=record["arxiv_id"], archivePrefix="arXiv")
    fields["note"] = f"Evidence access: {record['access_level']}; metadata is not independently verified"
    return "@misc{" + record["id"] + ",\n" + ",\n".join("  " + k + " = {" + _bib_escape(v) + "}" for k, v in fields.items()) + "\n}"


def _markdown(value):
    return html.escape(str(value), quote=False).replace("|", "&#124;").replace("`", "&#96;").replace("[", "&#91;").replace("]", "&#93;").replace("\r", " ").replace("\n", " ")


def documents_from_paths(paths):
    """Import explicitly chosen local material; never infer publication metadata."""
    from .research import read_source
    if not isinstance(paths, (list, tuple)) or len(paths) > 12:
        raise LibraryError("provide at most twelve local source paths")
    documents = []
    for value in paths:
        path = Path(value).resolve()
        raw_digest, pages = read_source(path)
        text = "\n\n".join(f"[Page {page}]\n{body}" if page else body for page, body in pages)
        metadata_only = "材料类型：出版元数据" in text or "# Crossref 题录检索" in text
        documents.append({"id": "local-" + raw_digest[:24], "title": path.name, "authors": [], "year": None,
                          "doi": None, "url": None, "provider": "local_file", "metadata_origin": "local_document",
                          "access_level": "metadata" if metadata_only else "fulltext", "text": text,
                          "local_text_path": None,
                          "local_source_path": str(path), "abstract": "", "license": None,
                          "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "public": False})
    return documents


def organize_documents(documents, library_path: Path, dest: Path, collection="默认文库", *, folder_id=None):
    """Store papers or an existing downloaded documents.json, then export its project."""
    if isinstance(documents, (str, Path)):
        path = Path(documents)
        if not path.is_file() or path.stat().st_size > MAX_BATCH_BYTES:
            raise LibraryError("documents.json is missing or exceeds 24 MiB")
        documents = json.loads(path.read_text(encoding="utf-8-sig"))
    library = LiteratureLibrary(library_path)
    ingested = library.ingest(documents, collection, folder_id=folder_id)
    exported = library.export(dest, None if folder_id else collection, folder_id=folder_id)
    return {"status": "organized", "database": str(library.path), "collection": ingested["collection"],
            "ingest": ingested, "exports": exported, "report": exported["markdown"],
            "scientific_status": "not_evaluated"}
