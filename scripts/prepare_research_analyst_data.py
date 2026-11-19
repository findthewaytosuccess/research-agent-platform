"""Prepare the pinned BEIR SciFact sample and public demo literature; never read expert labels for ranking."""

import argparse
import csv
import hashlib
import html
import io
import json
from pathlib import Path
import random
import re
import sys
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.library import LiteratureLibrary
from reproproof.paper_input import pdf_text
from reproproof.analyst.pilot import PUBLIC_HASHES

SCI = "b3b5335604bf5ee3c4447671af975ea25143d4f5"
QREL = "2938d17dc3b09882fdb8c12bbbe2e2dc0e75a029"
FILES = {
    "corpus.parquet": (
        "https://huggingface.co/datasets/BeIR/scifact/resolve/"
        + SCI
        + "/corpus/corpus-00000-of-00001.parquet",
        "243324b35f03d82bd6d98a5f575966876e86cad7ce16e5333a35b1b793dc4f45",
    ),
    "queries.parquet": (
        "https://huggingface.co/datasets/BeIR/scifact/resolve/"
        + SCI
        + "/queries/queries-00000-of-00001.parquet",
        "1c37956c5dc8b810b60302323c24d1a9e79e26411ba8f5ad9d0888642e2a9034",
    ),
    "test.tsv": (
        "https://huggingface.co/datasets/BeIR/scifact-qrels/resolve/" + QREL + "/test.tsv",
        "0864bb985e0ca2367ba217977e72004d549054b2b06666ed9d4825ac7c21284c",
    ),
}
PAPERS = ("2212.10496", "2303.07678", "2110.02642", "2201.07284", "2109.05257", "1803.08475", "2010.16011")


def get(url):
    with urlopen(Request(url, headers={"User-Agent": "ReproProof research acceptance"}), timeout=50) as f:
        data = f.read(32 * 1024**2 + 1)
    if len(data) > 32 * 1024**2:
        raise ValueError("Download limit exceeded")
    return data


def prepare_dataset(dest):
    import pyarrow.parquet as pq  # Only the preparation utility needs a Parquet reader.

    dest.mkdir(parents=True, exist_ok=False)
    for name, (url, expected) in FILES.items():
        data = get(url)
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Pinned dataset bytes differ")
        (dest / name).write_bytes(data)
    corpus = pq.read_table(dest / "corpus.parquet").to_pylist()
    queries = {str(x["_id"]): x["text"] for x in pq.read_table(dest / "queries.parquet").to_pylist()}
    labels = {}
    for r in csv.DictReader(io.StringIO((dest / "test.tsv").read_text(encoding="utf8")), delimiter="\t"):
        if int(r["score"]) > 0:
            labels.setdefault(r["query-id"], []).append(r["corpus-id"])
    chosen = random.Random(42).sample(sorted(labels), 20)
    values = {
        "queries.json": [{"id": k, "question": queries[k]} for k in chosen],
        "qrels.json": {k: labels[k] for k in chosen},
        "corpus.json": [{"id": str(x["_id"]), "title": x["title"], "text": x["text"]} for x in corpus],
    }
    for name, value in values.items():
        raw = json.dumps(value, ensure_ascii=False).encode()
        if hashlib.sha256(raw).hexdigest() != PUBLIC_HASHES[name]:
            raise ValueError("Prepared data mismatch")
        (dest / name).write_bytes(raw)
    (dest / "provenance.json").write_text(
        json.dumps(
            {
                "sources": FILES,
                "sample_ids": chosen,
                "seed": 42,
                "corpus_size": len(corpus),
                "positive_test_queries": len(labels),
            },
            indent=2,
        ),
        encoding="utf8",
    )


def prepare_papers(root, dest):
    dest.mkdir(parents=True, exist_ok=False)
    lib = LiteratureLibrary(root / "library.sqlite")
    refs = {}
    for ident in PAPERS:
        landing = get("https://arxiv.org/abs/" + ident).decode()
        match = re.search(r'<meta name="citation_title" content="([^"]+)', landing)
        if not match:
            raise ValueError("Official title unavailable")
        title = html.unescape(match[1])
        raw = get("https://arxiv.org/pdf/" + ident)
        text, pages, _ = pdf_text(raw)
        norm = lambda s: re.sub(r"\W+", "", s).casefold()
        if norm(title) not in norm(pages[0]["text"][:2400]):
            raise ValueError("Opening title not identified")
        text = text.replace(chr(0), "�")
        pdf = dest / (ident + ".pdf")
        pdf.write_bytes(raw)
        snap = dest / (ident + ".txt")
        snap.write_bytes(text.encode())
        rec = {
            "title": title,
            "arxiv_id": ident,
            "provider": "arxiv",
            "public": True,
            "url": "https://arxiv.org/abs/" + ident,
            "access_level": "fulltext",
            "text_path": str(snap.resolve()),
            "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "text": text,
            "raw_path": str(pdf.resolve()),
            "raw_sha256": hashlib.sha256(raw).hexdigest(),
            "acquired_url": "https://arxiv.org/pdf/" + ident,
        }
        refs[ident] = "library:" + lib.ingest([rec], "analyst-demo")["paper_ids"][0]
    (dest / "materials.json").write_text(json.dumps(refs, indent=2), encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--library-root", type=Path, default=Path("runs"))
    p.add_argument("--kind", choices=("papers", "scifact"), required=True)
    a = p.parse_args()
    prepare_dataset(a.out) if a.kind == "scifact" else prepare_papers(a.library_root, a.out)
