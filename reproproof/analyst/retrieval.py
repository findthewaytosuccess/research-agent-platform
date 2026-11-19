"""Document-level retrieval ablation. The ranker has no qrels argument."""

from collections import Counter, defaultdict
import math
import time

from ..rag import _tokens, chunk_text

METRICS = ("recall10", "mrr10", "ndcg10")
METHODS = ("V0", "V1", "V2")


class BM25:
    def __init__(self, corpus):
        self.docs = {}
        self.postings = defaultdict(list)
        self.parts = []
        self.lengths = []
        for d in corpus:
            ident = d["id"]
            if not isinstance(ident, str) or ident in self.docs:
                raise ValueError("Duplicate or invalid document ID")
            self.docs[ident] = d
            for part in chunk_text(d["title"] + "\n" + d["text"]):
                i = len(self.parts)
                terms = Counter(_tokens(part["text"]))
                self.parts.append((ident, part["text"]))
                self.lengths.append(sum(terms.values()))
                for term, n in terms.items():
                    self.postings[term].append((i, n))
        self.avg = sum(self.lengths) / max(1, len(self.lengths)) or 1

    def rank(self, q, k=50):
        scores = defaultdict(float)
        n = len(self.parts)
        for term in sorted(set(_tokens(q))):
            rows = self.postings.get(term, ())
            idf = math.log1p((n - len(rows) + 0.5) / (len(rows) + 0.5))
            for i, tf in rows:
                scores[i] += idf * tf * 2.5 / (tf + 1.5 * (0.25 + 0.75 * self.lengths[i] / self.avg))
        best = {}
        for i in sorted(scores):
            ident, s = self.parts[i]
            if ident not in best or scores[i] > best[ident][0]:
                best[ident] = (scores[i], s)
        # Zero-score documents remain eligible if fewer than k match.
        ranked = sorted(self.docs, key=lambda d: (-best.get(d, (0, ""))[0], d))[:k]
        return ranked, {d: best.get(d, (0, self.docs[d]["text"]))[1] for d in ranked}


def fuse(ranks):
    scores = defaultdict(float)
    for ranking in ranks:
        for i, d in enumerate(ranking, 1):
            scores[d] += 1 / (60 + i)
    return sorted(scores, key=lambda d: (-scores[d], d))[:50]


def metrics(ranking, positive):
    positive = set(positive)
    if not positive or len(set(ranking)) != len(ranking):
        raise ValueError("Unscorable relevance set or repeated document")
    hits = [i for i, d in enumerate(ranking[:10], 1) if d in positive]
    dcg = sum(1 / math.log2(i + 1) for i in hits)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(10, len(positive)) + 1))
    return dict(recall10=len(hits) / len(positive), mrr10=1 / hits[0] if hits else 0.0, ndcg10=dcg / ideal)


def rerank(candidates, docs, snips, query, first, meter, adaptive=False):
    agreement = len(set(first[:10]) & set(candidates[:10]))
    count, chars = (50, 260) if not adaptive else ((16, 160) if agreement >= 7 else (28, 210))
    visible = candidates[:count]
    pool = [{"id": d, "title": docs[d]["title"][:140], "snippet": snips[d][:chars]} for d in visible]
    order = meter.call(
        "rerank", 'Select and order the most relevant up to 10 unique IDs from these candidates for this query. Return {"promote":[string IDs]}. Remaining candidates keep RRF order. Do not answer the scientific question.',
        {"query": query, "candidates": pool}, 450
    )["promote"]
    if (not isinstance(order, list) or not 1 <= len(order) <= min(10, len(visible))
            or any(type(k) is not str or k not in visible for k in order) or len(set(order)) != len(order)):
        raise ValueError("invalid_ranking")
    return order + [d for d in candidates if d not in order], [len(p["snippet"]) for p in pool]


def rank_queries(corpus, queries, meter, checkpoint=None, *, adaptive=False):
    index = BM25(corpus)
    rows = []
    for q in queries:
        started = time.monotonic()
        calls = len(meter.calls)
        tokens = meter.tokens
        first, snips = index.rank(q["question"])
        row = dict(id=q["id"], question=q["question"], V0=first, retrievals=1)
        try:
            ext = meter.call(
                "expand",
                'Generate 1 or 2 complementary lexical search formulations for scholarly retrieval. Preserve intent. Return {"queries":[strings]}.',
                q["question"],
                320,
            )["queries"]
            if (
                not isinstance(ext, list)
                or not 1 <= len(ext) <= 2
                or not all(type(x) is str and 1 <= len(x.strip()) <= 500 for x in ext)
            ):
                raise ValueError("invalid_expansion")
            row["expansions"] = list(dict.fromkeys(x.strip() for x in ext if x.strip() != q["question"]))
            ranks = [first]
            for text in row["expansions"]:
                rank, extra = index.rank(text)
                ranks.append(rank)
                snips.update(extra)
            candidates = fuse(ranks)
            row.update(V1=candidates, retrievals=len(ranks))
            row["V2"], row["snippet_chars"] = rerank(
                candidates, index.docs, snips, q["question"], first, meter, adaptive
            )
        except (ValueError, KeyError, TypeError, OSError) as e:
            row["error"] = type(e).__name__
        row.update(
            seconds=round(time.monotonic() - started, 3),
            model_calls=len(meter.calls) - calls,
            tokens=meter.tokens - tokens,
        )
        rows.append(row)
        if checkpoint:
            checkpoint(rows)
    return rows


def score(ranks, labels):
    if not isinstance(ranks, list) or not 1 <= len(ranks) <= 64 or not isinstance(labels, dict):
        raise ValueError("Invalid retrieval protocol")
    if len({r["id"] for r in ranks}) != len(ranks) or set(labels) != {r["id"] for r in ranks}:
        raise ValueError("Query set differs from frozen labels")
    result = []
    for r in ranks:
        relevant = labels[r["id"]]
        if not isinstance(relevant, list) or not relevant or not all(isinstance(x, str) for x in relevant):
            raise ValueError("Invalid qrels")
        if "V2" in r and ("V1" not in r or set(r["V2"]) != set(r["V1"])):
            raise ValueError("Reranking changed candidate set")
        item = dict(
            query_id=r["id"],
            question=r["question"],
            error=r.get("error"),
            model_calls=r["model_calls"],
            tokens=r["tokens"],
            seconds=r["seconds"],
            retrievals=r["retrievals"],
            methods={},
        )
        for method in METHODS:
            ids = r.get(method, [])
            if not isinstance(ids, list) or len(ids) > 50 or any(type(d) is not str for d in ids):
                raise ValueError("Invalid ranking")
            item["methods"][method] = dict(
                status="ok" if method in r else "failed", top10=ids[:10], **metrics(ids, relevant)
            )
        item["paired_delta"] = {
            pair: {k: item["methods"][b][k] - item["methods"][a][k] for k in METRICS}
            for pair, a, b in (("V1-V0", "V0", "V1"), ("V2-V1", "V1", "V2"), ("V2-V0", "V0", "V2"))
        }
        result.append(item)
    macro = {m: {k: sum(x["methods"][m][k] for x in result) / len(result) for k in METRICS} for m in METHODS}
    return dict(
        rows=result,
        macro=macro,
        denominator=len(result),
        failures={m: sum(x["methods"][m]["status"] == "failed" for x in result) for m in METHODS},
        metric_scope="binary judged relevance; failed method/query scores zero; macro over all frozen queries",
    )


def conclusion(result):
    delta = result["macro"]["V2"]["ndcg10"] - result["macro"]["V1"]["ndcg10"]
    direction = "削弱" if delta < 0 else "仍不足" if delta == 0 or result["failures"]["V2"] else "支持"
    return {
        "assessment": direction,
        "priority": "lower" if direction != "支持" else "retain",
        "paired_ndcg_delta": delta,
        "statement": f"在 {result['denominator']} 个冻结查询上，V2 相对 V1 的宏平均 nDCG@10 差值为 {delta:+.4f}，重排假设的样本内判读为{direction}。",
    }


def evaluate_frozen(ranks, labels, protocol, corpus, queries):
    if protocol.get("handler") != "retrieval_ablation.v1" or protocol.get("queries") != [
        r["id"] for r in ranks
    ]:
        raise ValueError("Frozen query protocol does not match the observed rankings")
    if len(queries) != len(ranks) or len(corpus) != protocol.get("documents"):
        raise ValueError("Frozen corpus mismatch")
    index = BM25(corpus)
    for q, row in zip(queries, ranks):
        if q["id"] != row["id"] or q["question"] != row["question"]:
            raise ValueError("Frozen question mismatch")
        first = index.rank(q["question"])[0]
        if first != row["V0"]:
            raise ValueError("BM25 replay differs")
        if "V1" in row:
            ext = row["expansions"]
            if len(ext) > 2 or row["V1"] != fuse([first, *[index.rank(v)[0] for v in ext]]):
                raise ValueError("RRF replay differs")
    return score(ranks, labels)
