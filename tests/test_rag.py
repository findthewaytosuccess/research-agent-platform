import hashlib
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.rag import RagStore, chunk_text, MAX_DOCUMENT_BYTES


def paper(pid, text, level="abstract", **extra):
    return {"id": pid, "title": pid + " research", "text": text, "access_level": level,
            "url": "https://example.org/" + pid, "provider": "test-fixture", **extra}


class SmallEmbeddingDouble:
    """Explicit test double: stable finite vectors, not a scientific embedding model."""
    def __init__(self):
        self.passages = 0

    def passage_embed(self, texts):
        for text in texts:
            self.passages += 1
            yield [1.0, float("thermal" in text), float("protein" in text)]

    def query_embed(self, text):
        yield [1.0, float("thermal" in text), float("protein" in text)]


class RagTests(unittest.TestCase):
    def test_persistent_dedup_versions_and_latest_scope(self):
        with TemporaryDirectory() as temp:
            db = Path(temp) / "knowledge.sqlite3"
            with RagStore(db) as store:
                first = store.ingest([paper("one", "thermal conductivity composite")])
                second = store.ingest([paper("one", "thermal conductivity composite")])
                self.assertEqual(first["documents_added"], 1)
                self.assertEqual(second["documents_unchanged"], 1)
                self.assertEqual(second["chunks_added"], 0)
                old = store.search("thermal")[0]
                update = store.ingest([paper("one", "protein synthesis measurement")])
                self.assertEqual(update["documents_updated"], 1)
                self.assertEqual(store.stats()["versions"], 2)
                self.assertEqual(store.search("thermal"), [])
                self.assertNotEqual(store.search("protein")[0]["version_id"], old["version_id"])
            with RagStore(db) as reopened:
                self.assertEqual(reopened.search("protein")[0]["document_id"], "one")
                self.assertEqual(reopened.stats()["documents"], 1)

    def test_offsets_lines_and_overlap_preserve_exact_source(self):
        text = "  Introduction\n\n" + ("Thermal conductivity varies with temperature.\n" * 80) + "\nConclusion.  "
        chunks = list(chunk_text(text))
        self.assertGreater(len(chunks), 2)
        for chunk in chunks:
            self.assertEqual(text[chunk["char_start"]:chunk["char_end"]], chunk["text"])
            self.assertEqual(text[:chunk["char_start"]].count("\n") + 1, chunk["source_line_start"])
            self.assertEqual(text[:chunk["char_end"]].count("\n") + 1, chunk["source_line_end"])
            self.assertLessEqual(len(chunk["text"]), 1200)
        self.assertTrue(all(b["char_start"] < a["char_end"] for a, b in zip(chunks, chunks[1:])))
        with TemporaryDirectory() as temp, RagStore(Path(temp) / "db") as store:
            store.ingest([paper("one", text, "fulltext")])
            for hit in store.search("thermal", limit=50):
                self.assertEqual(text[hit["char_start"]:hit["char_end"]], hit["text"])

    def test_metadata_exclusion_relevance_and_private_document_isolation(self):
        with TemporaryDirectory() as temp, RagStore(Path(temp) / "db") as store:
            store.ingest([paper("material", "thermal conductivity polymer thermal interface resistance"),
                          paper("private", "thermal conductivity private secret result"),
                          paper("biology", "protein sequence binding interaction"),
                          paper("title_only", "thermal conductivity thermal", "metadata")])
            hits = store.search("thermal conductivity", document_ids=["material", "biology", "title_only"])
            self.assertEqual(hits[0]["document_id"], "material")
            self.assertNotIn("private", [h["document_id"] for h in hits])
            self.assertNotIn("title_only", [h["document_id"] for h in hits])
            self.assertEqual(store.search("thermal", document_ids=[]), [])
            self.assertEqual(store.search("thermal", document_ids=["not-present"]), [])
            self.assertEqual(hits[0]["retrieval_mode"], "lexical_bm25")
            self.assertIsNone(hits[0]["vector_score"])

    def test_dense_vectors_persist_and_same_content_is_embedded_once(self):
        with TemporaryDirectory() as temp:
            db = Path(temp) / "db"
            encoder = SmallEmbeddingDouble()
            with RagStore(db, embedding="fastembed", model="test-double", embedder=encoder) as store:
                store.ingest([paper("one", "thermal conductivity"), paper("alias", "thermal conductivity"),
                              paper("two", "protein synthesis")])
                self.assertEqual(encoder.passages, 2)
                self.assertEqual(store.stats()["embeddings"], 2)
                self.assertEqual(store.stats()["chunks"], 2)
                hits = store.search("thermal", document_ids=["one", "two"])
                self.assertEqual(hits[0]["document_id"], "one")
                self.assertEqual(hits[0]["retrieval_mode"], "hybrid_bm25_dense_rrf")
                self.assertIsNotNone(hits[0]["vector_score"])
                cid = hits[0]["chunk_id"]
            other = SmallEmbeddingDouble()
            with RagStore(db, embedding="fastembed", model="test-double", embedder=other) as store:
                self.assertEqual(store.search("thermal", document_ids=["one"])[0]["chunk_id"], cid)
                self.assertEqual(other.passages, 0)

    def test_bounded_input_hash_and_bool_limit_fail_before_writes(self):
        with TemporaryDirectory() as temp, RagStore(Path(temp) / "db") as store:
            for bad in [paper("one", "x" * (MAX_DOCUMENT_BYTES + 1)),
                        paper("one", "evidence", content_sha256="wrong"),
                        paper("one", "evidence", level="invented")]:
                with self.subTest(kind=bad.get("access_level")), self.assertRaises(ValueError):
                    store.ingest([paper("valid", "valid text"), bad])
                self.assertEqual(store.stats()["documents"], 0)
            with self.assertRaises(ValueError):
                store.search("thermal", limit=True)
            with self.assertRaises(ValueError):
                store.search("thermal", document_ids="one")

    def test_bad_embedding_rolls_back_instead_of_silent_lexical_fallback(self):
        class Invalid(SmallEmbeddingDouble):
            def passage_embed(self, texts):
                yield [float("nan"), 0]
        with TemporaryDirectory() as temp, RagStore(Path(temp) / "db", embedding="fastembed", embedder=Invalid()) as store:
            with self.assertRaisesRegex(ValueError, "finite"):
                store.ingest([paper("one", "thermal conductivity")])
            self.assertEqual(store.stats()["documents"], 0)
            self.assertEqual(store.stats()["chunks"], 0)

    def test_parameterized_document_scope_does_not_expand_sql(self):
        with TemporaryDirectory() as temp, RagStore(Path(temp) / "db") as store:
            store.ingest([paper("secret", "private protein result")])
            self.assertEqual(store.search("protein", document_ids=["' OR 1=1 --"]), [])


if __name__ == "__main__":
    unittest.main()
