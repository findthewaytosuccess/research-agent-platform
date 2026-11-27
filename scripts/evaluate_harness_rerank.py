"""Paired reranker evaluation. Ranking sees only public queries and corpus; scoring opens judgments later."""

import argparse
import csv
import hashlib
import json
import random
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.retrieval import BM25, rank_queries, rerank, metrics
from reproproof.analyst.model import Meter, save
from scripts.prepare_research_analyst_data import FILES
from reproproof.analyst.pilot import PUBLIC_HASHES


def evaluate(src, questions_file, dest):
    dest.mkdir(parents=True, exist_ok=False)
    for name in ("test.tsv", "queries.parquet"):
        if hashlib.sha256((src / name).read_bytes()).hexdigest() != FILES[name][1]:
            raise ValueError("Official dataset fingerprint differs")
    if (
        hashlib.sha256((src / "corpus.json").read_bytes()).hexdigest()
        != PUBLIC_HASHES["corpus.json"]
    ):
        raise ValueError("Use the public corpus")
    corpus = json.loads((src / "corpus.json").read_bytes())
    data = json.loads(questions_file.read_bytes())
    queries = [{"id": k, "question": data[k]} for k in sorted(data)]
    # Authenticate supplied public query strings against the pinned Parquet before any external call.
    import subprocess

    script = "import json,sys,pyarrow.parquet as p;print(json.dumps({str(x['_id']):x['text'] for x in p.read_table(sys.argv[1]).to_pylist()}))"
    parser = getattr(evaluate, "parser", sys.executable)
    verified = json.loads(
        subprocess.check_output([parser, "-c", script, str(src / "queries.parquet")])
    )
    if len(queries) != 12 or any(
        verified.get(q["id"]) != q["question"] for q in queries
    ):
        raise ValueError("New public query set required")
    save(
        dest / "freeze.json",
        dict(queries=queries, seed=419, arms=["full", "adaptive"], candidate_count=50),
    )
    full = Meter("deepseek", {"model_calls": 40, "total_tokens": 180000})
    slim = Meter("deepseek", {"model_calls": 20, "total_tokens": 100000})
    ranks = rank_queries(
        corpus, queries, full, lambda rows: save(dest / "full.json", rows), version=1
    )
    index = BM25(corpus)
    observed = []
    for q, r in zip(queries, ranks):
        item = {
            "id": q["id"],
            "V0": r["V0"],
            "V1": r.get("V1", []),
            "full": r.get("V2", []),
            "adaptive": [],
        }
        try:
            _, snips = index.rank(q["question"])
            for query in r["expansions"]:
                snips.update(index.rank(query)[1])
            item["adaptive"], chars = rerank(
                item["V1"], index.docs, snips, q["question"], item["V0"], slim, True
            )
            item["visible_candidates"] = len(chars)
        except (ValueError, KeyError, OSError) as exc:
            item["error"] = type(exc).__name__
        observed.append(item)
        save(dest / "ranks.json", observed)
    usages = {"full": full.summary(), "adaptive": slim.summary()}
    save(dest / "usage.json", usages)
    labels = {}
    with (src / "test.tsv").open(encoding="utf8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if int(r["score"]) > 0:
                labels.setdefault(r["query-id"], set()).add(r["corpus-id"])
    scores = []
    for row in observed:
        gold = labels[row["id"]]
        for arm in ("V0", "V1", "full", "adaptive"):
            rank = row[arm]
            scores.append(
                {
                    "qid": row["id"],
                    "arm": arm,
                    "success": bool(rank),
                    "recall50": len(set(rank[:50]) & gold) / len(gold),
                    **metrics(rank, gold),
                }
            )
    save(dest / "scores.json", scores)
    summary = {
        a: {
            k: mean(r[k] for r in scores if r["arm"] == a)
            for k in ("recall50", "recall10", "ndcg10", "success")
        }
        for a in ("V0", "V1", "full", "adaptive")
    }
    for a, u in usages.items():
        summary[a]["rerank_tokens"] = sum(
            c["usage"].get("total_tokens", 0)
            for c in u["calls"]
            if c["role"].startswith("rerank")
        )
    save(dest / "summary.json", summary)
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--parquet-python", default=sys.executable)
    a = p.parse_args()
    import subprocess

    src = a.source
    old = set(json.loads((src / "qrels.json").read_bytes()))
    ids = sorted(
        {
            r["query-id"]
            for r in csv.DictReader(
                (src / "test.tsv").read_text().splitlines(), delimiter="\t"
            )
            if int(r["score"]) > 0
        }
        - old
    )
    chosen = random.Random(419).sample(ids, 12)
    code = "import json,sys,pyarrow.parquet as p;print(json.dumps({str(x['_id']):x['text'] for x in p.read_table(sys.argv[1]).to_pylist()}))"
    rows = json.loads(
        subprocess.check_output(
            [a.parquet_python, "-c", code, str(src / "queries.parquet")]
        )
    )
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        queries = Path(tmp) / "queries.json"
        save(queries, {k: rows[k] for k in chosen})
        evaluate.parser = a.parquet_python
        print(evaluate(src, queries, a.out))
