"""Persistent, provenance-preserving RAG retrieval for a bounded local corpus.

BM25 needs only the standard library. Optional FastEmbed adds real local CPU
embeddings and reciprocal-rank fusion; a requested model never silently falls
back to lexical retrieval. Scores rank passages, not scientific truth.
"""
from bisect import bisect_right
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time


SCHEMA_VERSION = 1
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
MAX_BATCH_BYTES = 20 * 1024 * 1024
MAX_BATCH_DOCUMENTS = 50
MAX_SEARCH_CHUNKS = 20000
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 150
STOPWORDS = frozenset("a an and are as at be been by for from has have in is it its of on or that the their this to was were which with".split())


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _tokens(text):
    result = [t for t in re.findall(r"[a-z0-9]+", text.casefold()) if t not in STOPWORDS]
    for phrase in re.findall(r"[\u3400-\u9fff]+", text):
        result.extend(phrase[i:i + 2] for i in range(len(phrase) - 1))
        if len(phrase) == 1:
            result.append(phrase)
    return result


def chunk_text(text):
    """Yield exact source slices with physical text line and paragraph numbers."""
    newlines = [i for i, c in enumerate(text) if c == "\n"]
    paragraphs = [m.start() for m in re.finditer(r"\n\s*\n", text)]
    start = 0
    while start < len(text):
        while start < len(text) and text[start].isspace():
            start += 1
        if start >= len(text):
            break
        end = min(start + CHUNK_CHARS, len(text))
        if end < len(text):
            # Prefer a paragraph/line end, otherwise a word boundary, within the last third.
            lower = start + CHUNK_CHARS * 2 // 3
            split = text.rfind("\n", lower, end)
            if split < lower:
                split = text.rfind(" ", lower, end)
            if split >= lower:
                end = split
        while end > start and text[end - 1].isspace():
            end -= 1
        yield {"text": text[start:end], "char_start": start, "char_end": end,
               "source_line_start": bisect_right(newlines, start - 1) + 1,
               "source_line_end": bisect_right(newlines, end - 1) + 1,
               "paragraph_start": bisect_right(paragraphs, start - 1) + 1,
               "paragraph_end": bisect_right(paragraphs, end - 1) + 1}
        if end == len(text) or not text[end:].strip():
            break
        start = max(start + 1, end - CHUNK_OVERLAP)


class RagStore:
    def __init__(self, path: Path, embedding="lexical", model="BAAI/bge-small-en-v1.5",
                 cache_dir: Path | None = None, *, embedder=None):
        if embedding not in {"lexical", "fastembed"}:
            raise ValueError("embedding must be lexical or fastembed")
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("model must be a nonempty identifier")
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.embedding = "lexical" if os.getenv("REPROPROOF_NO_LOCAL_MODELS") == "1" else embedding
        self.model = model
        self.cache_dir = Path(cache_dir).resolve() if cache_dir else self.path.parent / "embedding-cache"
        self._embedder = embedder
        self._db = sqlite3.connect(self.path, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS documents(
                document_id TEXT PRIMARY KEY, current_version TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS versions(
                version_id TEXT PRIMARY KEY, document_id TEXT NOT NULL,
                content_sha256 TEXT NOT NULL, access_level TEXT NOT NULL,
                metadata_json TEXT NOT NULL, source_text TEXT NOT NULL,
                created_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS versions_doc ON versions(document_id);
            CREATE TABLE IF NOT EXISTS chunks(
                chunk_id TEXT PRIMARY KEY, content_sha256 TEXT NOT NULL,
                text TEXT NOT NULL, char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
                source_line_start INTEGER NOT NULL, source_line_end INTEGER NOT NULL,
                paragraph_start INTEGER NOT NULL, paragraph_end INTEGER NOT NULL,
                terms_json TEXT NOT NULL, term_count INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS version_chunks(
                version_id TEXT NOT NULL REFERENCES versions(version_id),
                chunk_id TEXT NOT NULL REFERENCES chunks(chunk_id),
                PRIMARY KEY(version_id, chunk_id));
            CREATE TABLE IF NOT EXISTS embeddings(
                chunk_id TEXT NOT NULL REFERENCES chunks(chunk_id),
                model TEXT NOT NULL, dimensions INTEGER NOT NULL,
                vector_json TEXT NOT NULL, PRIMARY KEY(chunk_id, model));
        """)
        row = self._db.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
        if row and int(row[0]) != SCHEMA_VERSION:
            self.close()
            raise ValueError("RAG database schema is not supported; preserve it and use a new database")
        self._db.execute("INSERT OR IGNORE INTO settings VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
        self._db.commit()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None

    @property
    def retrieval_mode(self):
        return "hybrid_bm25_dense_rrf" if self.embedding == "fastembed" else "lexical_bm25"

    def _encoder(self):
        if self._embedder is None:
            try:
                from fastembed import TextEmbedding
            except ImportError as exc:
                raise RuntimeError("FastEmbed is required for dense RAG; use the project .venv or explicitly select lexical") from exc
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._embedder = TextEmbedding(model_name=self.model, cache_dir=str(self.cache_dir),
                                              threads=2, providers=["CPUExecutionProvider"])
            except Exception as exc:
                raise RuntimeError("The requested local embedding model could not load; no lexical fallback ran") from exc
        return self._embedder

    @staticmethod
    def _vector(value):
        try:
            vector = [float(v) for v in value]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("embedding must be a finite numeric vector") from exc
        if not 1 <= len(vector) <= 8192 or not all(math.isfinite(v) for v in vector):
            raise ValueError("embedding must have 1–8192 finite dimensions")
        norm = math.sqrt(sum(v * v for v in vector))
        if not math.isfinite(norm) or norm <= 0:
            raise ValueError("embedding must have a finite nonzero norm")
        return [v / norm for v in vector]

    def _ensure_vectors(self, rows):
        if self.embedding != "fastembed" or not rows:
            return
        # Deduplicate identical content even if it occurs under multiple document IDs.
        missing = {}
        for row in rows:
            if not self._db.execute("SELECT 1 FROM embeddings WHERE chunk_id=? AND model=?",
                                    (row["chunk_id"], self.model)).fetchone():
                missing[row["chunk_id"]] = row["text"]
        if not missing:
            return
        model = self._encoder()
        pairs = list(missing.items())
        existing = self._db.execute("SELECT dimensions FROM embeddings WHERE model=? LIMIT 1", (self.model,)).fetchone()
        expected_dim = existing[0] if existing else None
        for begin in range(0, len(pairs), 32):
            batch = pairs[begin:begin + 32]
            vectors = list(model.passage_embed([text for _, text in batch]))
            if len(vectors) != len(batch):
                raise ValueError("embedding model returned the wrong number of vectors")
            for (cid, _), raw in zip(batch, vectors):
                vector = self._vector(raw)
                expected_dim = expected_dim or len(vector)
                if len(vector) != expected_dim:
                    raise ValueError("embedding dimensions changed for the recorded model")
                self._db.execute("INSERT INTO embeddings VALUES(?,?,?,?)",
                                 (cid, self.model, len(vector), json.dumps(vector, allow_nan=False)))

    def ingest(self, papers: list[dict]):
        """Persist source snapshots and immutable versions; metadata stays non-retrievable."""
        if not isinstance(papers, list) or len(papers) > MAX_BATCH_DOCUMENTS:
            raise ValueError("ingest accepts at most 50 papers")
        prepared, batch_size = [], 0
        for paper in papers:
            if not isinstance(paper, dict):
                raise ValueError("each paper must be an object")
            pid = paper.get("id")
            if not isinstance(pid, str) or not pid.strip() or len(pid) > 512:
                raise ValueError("paper id must contain 1–512 characters")
            text = paper.get("text", "")
            if not isinstance(text, str) or "\x00" in text:
                raise ValueError("paper text must be text, not binary data")
            size = len(text.encode("utf-8"))
            batch_size += size
            if size > MAX_DOCUMENT_BYTES or batch_size > MAX_BATCH_BYTES:
                raise ValueError("RAG ingest exceeds the 5 MiB document or 20 MiB batch limit")
            level = paper.get("access_level", "metadata")
            if level not in {"metadata", "abstract", "fulltext"}:
                raise ValueError("access_level must be metadata, abstract or fulltext")
            digest = _hash(text)
            declared = paper.get("content_sha256")
            if declared and declared != digest:
                raise ValueError("paper content_sha256 does not match the exact supplied text")
            metadata = {k: paper.get(k) for k in ("title", "authors", "doi", "arxiv_id", "url", "provider", "year", "license", "raw_path", "text_path", "public", "version")}
            if not isinstance(metadata["title"], str) or not metadata["title"].strip():
                raise ValueError("paper title is required")
            # Only explicit metadata fields are retained; arbitrary payload fields are ignored.
            meta_json = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
            if len(meta_json.encode("utf-8")) > 128 * 1024:
                raise ValueError("paper metadata exceeds the 128 KiB limit")
            version = _hash(pid + "\0" + digest + "\0" + level)
            prepared.append((pid, version, digest, level, meta_json, text))
        result = {"document_ids": [], "documents_added": 0, "documents_updated": 0,
                  "documents_unchanged": 0, "chunks_added": 0, "metadata_only": 0,
                  "embedding": self.embedding, "model": self.model if self.embedding == "fastembed" else None,
                  "retrieval_mode": self.retrieval_mode}
        with self._db:
            for pid, version, digest, level, meta_json, text in prepared:
                previous = self._db.execute("SELECT current_version FROM documents WHERE document_id=?", (pid,)).fetchone()
                if not previous:
                    result["documents_added"] += 1
                elif previous[0] == version:
                    result["documents_unchanged"] += 1
                else:
                    result["documents_updated"] += 1
                self._db.execute("INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?,?,?)",
                                 (version, pid, digest, level, meta_json, text, time.time()))
                self._db.execute("INSERT INTO documents VALUES(?,?) ON CONFLICT(document_id) DO UPDATE SET current_version=excluded.current_version",
                                 (pid, version))
                if pid not in result["document_ids"]:
                    result["document_ids"].append(pid)
                if level == "metadata" or not text.strip():
                    result["metadata_only"] += 1
                    continue
                for chunk in chunk_text(text):
                    cid = "ch_" + _hash(digest + ":" + str(chunk["char_start"]) + ":" + str(chunk["char_end"]))[:24]
                    terms = Counter(_tokens(chunk["text"]))
                    cur = self._db.execute("INSERT OR IGNORE INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (cid, digest, chunk["text"], chunk["char_start"], chunk["char_end"],
                         chunk["source_line_start"], chunk["source_line_end"], chunk["paragraph_start"],
                         chunk["paragraph_end"], json.dumps(terms, ensure_ascii=False), sum(terms.values())))
                    result["chunks_added"] += cur.rowcount
                    self._db.execute("INSERT OR IGNORE INTO version_chunks VALUES(?,?)", (version, cid))
            if self.embedding == "fastembed":
                self._ensure_vectors(self._rows(result["document_ids"]))
        result["stats"] = self.stats()
        return result

    def _rows(self, document_ids):
        params = []
        scope = ""
        if document_ids is not None:
            if not isinstance(document_ids, list) or len(document_ids) > 500 or any(not isinstance(v, str) or not v for v in document_ids):
                raise ValueError("document_ids must be a list of at most 500 nonempty strings")
            if not document_ids:
                return []
            scope = " AND d.document_id IN (" + ",".join("?" for _ in document_ids) + ")"
            params.extend(document_ids)
        rows = self._db.execute("""SELECT c.*, d.document_id, v.version_id, v.access_level, v.metadata_json
            FROM documents d JOIN versions v ON v.version_id=d.current_version
            JOIN version_chunks vc ON vc.version_id=v.version_id JOIN chunks c ON c.chunk_id=vc.chunk_id
            WHERE v.access_level IN ('abstract','fulltext')""" + scope + " ORDER BY d.document_id,c.char_start LIMIT ?",
            (*params, MAX_SEARCH_CHUNKS + 1)).fetchall()
        if len(rows) > MAX_SEARCH_CHUNKS:
            raise ValueError("search scope exceeds 20000 chunks; restrict document_ids")
        return rows

    def search(self, query: str, limit=8, document_ids: list | None = None, *, read_single_excerpt=False):
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise ValueError("query must contain 1–2000 characters")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be an integer in [1,50]")
        rows = self._rows(document_ids)
        if not rows:
            return []
        terms = [json.loads(r["terms_json"]) for r in rows]
        wanted = set(_tokens(query))
        frequency = {term: sum(term in counts for counts in terms) for term in wanted}
        average = sum(r["term_count"] for r in rows) / len(rows) or 1
        bm25 = []
        for row, counts in zip(rows, terms):
            score = 0.0
            for term in wanted:
                count = counts.get(term, 0)
                if count:
                    idf = math.log(1 + (len(rows) - frequency[term] + 0.5) / (frequency[term] + 0.5))
                    score += idf * count * 2.5 / (count + 1.5 * (0.25 + 0.75 * row["term_count"] / average))
            bm25.append(score)
        lexical_rank = sorted((i for i in range(len(rows)) if bm25[i] > 0), key=lambda i: (-bm25[i], rows[i]["chunk_id"]))
        vector_scores = [None] * len(rows)
        fusion = {}
        for rank, idx in enumerate(lexical_rank, 1):
            fusion[idx] = 1 / (60 + rank)
        if self.embedding == "fastembed":
            with self._db:
                self._ensure_vectors(rows)
            raw_query = list(self._encoder().query_embed(query))
            if len(raw_query) != 1:
                raise ValueError("embedding model must return one query vector")
            qv = self._vector(raw_query[0])
            for idx, row in enumerate(rows):
                vector = json.loads(self._db.execute("SELECT vector_json FROM embeddings WHERE chunk_id=? AND model=?",
                                                    (row["chunk_id"], self.model)).fetchone()[0])
                if len(vector) != len(qv):
                    raise ValueError("query/document embedding dimensions do not match")
                vector_scores[idx] = sum(a * b for a, b in zip(vector, qv))
            dense_rank = sorted(range(len(rows)), key=lambda i: (-vector_scores[i], rows[i]["chunk_id"]))
            for rank, idx in enumerate(dense_rank, 1):
                fusion[idx] = fusion.get(idx, 0) + 1 / (60 + rank)
        mode = self.retrieval_mode
        if read_single_excerpt and not fusion and document_ids and len(document_ids) == len(rows) == 1:
            # The complete explicitly selected source fits in one passage, even with no shared words.
            fusion[0] = 0.0
            mode = "explicit_single_excerpt"
        ordered = sorted(fusion, key=lambda i: (-fusion[i], rows[i]["chunk_id"]))
        hits, included = [], set()
        for idx in ordered:
            row = rows[idx]
            if row["chunk_id"] in included:
                continue
            included.add(row["chunk_id"])
            metadata = json.loads(row["metadata_json"])
            hit = {k: row[k] for k in ("chunk_id", "document_id", "version_id", "access_level", "content_sha256", "text",
                                       "char_start", "char_end", "source_line_start", "source_line_end", "paragraph_start", "paragraph_end")}
            hit.update({k: metadata.get(k) for k in ("title", "authors", "doi", "arxiv_id", "url", "provider", "year", "license")})
            hit.update(score=fusion[idx], bm25_score=bm25[idx], vector_score=vector_scores[idx],
                       retrieval_mode=mode, embedding_model=self.model if self.embedding == "fastembed" else None)
            hits.append(hit)
            if len(hits) == limit:
                break
        return hits

    def stats(self):
        counts = {name: self._db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
                  for name in ("documents", "versions", "chunks", "embeddings")}
        counts.update(schema_version=SCHEMA_VERSION, database=str(self.path), embedding=self.embedding,
                      embedding_model=self.model if self.embedding == "fastembed" else None,
                      retrieval_mode=self.retrieval_mode,
                      vectors_for_current_model=self._db.execute("SELECT COUNT(*) FROM embeddings WHERE model=?", (self.model,)).fetchone()[0])
        return counts
