"""Compare production candidate ordering on every judged BEIR SciFact query, without model calls."""

import argparse
import csv
import io
import json
import statistics
import sys
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reproproof.analyst import retrieval


def evaluate(archive, split):
    with ZipFile(archive) as data:
        corpus = [
            {"id": row["_id"], "title": row["title"], "text": row["text"]}
            for row in map(json.loads, data.read("scifact/corpus.jsonl").splitlines())
        ]
        queries = {row["_id"]: row["text"] for row in map(json.loads, data.read("scifact/queries.jsonl").splitlines())}
        judgments = list(csv.DictReader(io.StringIO(data.read(f"scifact/qrels/{split}.tsv").decode()), delimiter="\t"))
    query_ids = sorted({row["query-id"] for row in judgments})
    chunk_index = retrieval.BM25(corpus)
    predictions = {}
    with retrieval.document_index(corpus) as doc_db:
        for query_id in query_ids:
            query = queries[query_id]
            old, _ = retrieval.candidate_pool(chunk_index, query, [])
            new, _ = retrieval.candidate_pool(chunk_index, query, [], document_db=doc_db)
            if len(old) != len(set(old)) or set(old) != set(new) or len(old) != len(new):
                raise ValueError("Candidate pool membership or uniqueness changed")
            predictions[query_id] = {"v2": old, "v3": new}

    positives = {qid: set() for qid in query_ids}
    for judgment in judgments:
        if float(judgment["score"]) > 0:
            positives[judgment["query-id"]].add(judgment["corpus-id"])
    rows = {}
    for qid, outputs in predictions.items():
        rows[qid] = {}
        for arm, ids in outputs.items():
            score = retrieval.metrics(ids, positives[qid])
            score["recall100"] = len(positives[qid].intersection(ids[:100])) / len(positives[qid])
            rows[qid][arm] = score
    summary = {
        arm: {name: statistics.mean(item[arm][name] for item in rows.values())
              for name in ("ndcg10", "recall10", "mrr10", "recall100")}
        for arm in ("v2", "v3")
    }
    deltas = [item["v3"]["ndcg10"] - item["v2"]["ndcg10"] for item in rows.values()]
    return {
        "split": split, "queries": len(rows), "documents": len(corpus),
        "protocol": "No query expansions, no model reranker, identical candidate set per query",
        "summary": summary,
        "paired_ndcg10": {"improved": sum(d > 0 for d in deltas), "declined": sum(d < 0 for d in deltas),
                          "tied": deltas.count(0)},
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="Official BEIR scifact.zip")
    parser.add_argument("--split", choices=["train", "test"], default="test")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.archive, args.split)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2))
