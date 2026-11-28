"""Document-level retrieval ablation. The ranker has no qrels argument."""

from collections import Counter, defaultdict
from contextlib import closing, contextmanager
import sqlite3
import math
import time

from ..rag import _tokens, chunk_text

METRICS = ("recall10", "mrr10", "ndcg10")
METHODS = ("V0", "V1", "V2")


class BM25:
    def __init__(self, corpus):
        self.docs = {}
        self.postings = defaultdict(list)
        self.titles = defaultdict(list)
        self.parts = []
        self.lengths = []
        for d in corpus:
            ident = d["id"]
            if not isinstance(ident, str) or ident in self.docs:
                raise ValueError("Duplicate or invalid document ID")
            self.docs[ident] = d
            title_terms = Counter(_tokens(d["title"]))
            title_length = sum(title_terms.values())
            for term,tf in title_terms.items():
                self.titles[term].append((ident, tf / (tf + .5 + .03 * title_length)))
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


def default_ranker_version():
    with closing(sqlite3.connect(":memory:")) as db:
        enabled = db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]
    return 3 if enabled else 2


@contextmanager
def document_index(corpus, enabled=True):
    """Build one in-memory, document-length BM25 index for all queries in this run."""
    if not enabled:
        yield None
        return
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE VIRTUAL TABLE paper USING fts5(id UNINDEXED, body, tokenize='porter unicode61')")
        db.executemany("INSERT INTO paper VALUES(?, ?)", (
            (doc["id"], " ".join(_tokens(doc["title"] + "\n" + doc["text"]))) for doc in corpus
        ))
        yield db


def order_documents(db, question, candidates):
    # _tokens emits only alphanumeric tokens and Han characters. Quote every literal for FTS.
    terms = sorted(set(_tokens(question)))
    if not terms:
        return candidates
    expression = " OR ".join(f'"{term}"' for term in terms)
    rows = db.execute("SELECT id FROM paper WHERE paper MATCH ? ORDER BY rank, id LIMIT 100", (expression,))
    positions = {doc_id: i for i, (doc_id,) in enumerate(rows)}
    # Stable sort preserves the existing order of candidates outside the document ranking.
    return sorted(candidates, key=lambda doc: positions.get(doc, len(positions)))


def candidate_pool(index, question, expansions, *, promote_titles=False, document_db=None, depth=100, channel="baseline"):
    """Build the requested candidate set, then optionally reorder the unexpanded query within it."""
    if type(depth) is not int or not 1 <= depth <= 200 or channel not in {"baseline", "entity", "latent"}:
        raise ValueError("Invalid candidate strategy or depth")
    first,snips = index.rank(question,100)
    terms = set(_tokens(question))
    title_scores = defaultdict(float)
    for term in sorted(terms):
        hits = index.titles.get(term,())
        idf = math.log1p((len(index.docs)-len(hits)+.5)/(len(hits)+.5))
        for doc,tf in hits:
            title_scores[doc] += idf*tf
    titles = sorted(title_scores,key=lambda d:(-title_scores[d],d))[:100]
    ranks = [(first,1.5),(titles,.8)]
    original_ranks=[first[:50]]
    for expansion in expansions:
        ranked,more = index.rank(expansion,100)
        original_ranks.append(ranked[:50])
        overlap = len(set(first[:20]) & set(ranked[:20])) / max(1,min(20,len(first)))
        if overlap or terms.intersection(_tokens(expansion)):
            ranks.append((ranked,.35+.65*overlap))
            for doc,snippet in more.items():
                snips.setdefault(doc,snippet)
    scores=defaultdict(float)
    for rank,weight in ranks:
        for position,doc in enumerate(rank,1):
            scores[doc] += weight/(60+position)
    broad=sorted(scores,key=lambda d:(-scores[d],d))
    head=[] if promote_titles else fuse(original_ranks)
    if depth>100:
        broad=list(dict.fromkeys(broad+index.rank(question,depth)[0]))
    if channel!="baseline":
        from .candidates import CandidateIndex
        if not hasattr(index,"auxiliary"):index.auxiliary=CandidateIndex(index.docs)
        alternate=index.auxiliary.lexical(question,depth)
        from itertools import zip_longest
        if channel=="latent":
            alternate=list(dict.fromkeys(v for pair in zip_longest(alternate,index.auxiliary.semantic(question,depth)) for v in pair if v is not None))
        broad=list(dict.fromkeys(v for pair in zip_longest(broad,alternate) for v in pair if v is not None))
    ids=list(dict.fromkeys(head+broad))[:depth]
    if document_db is not None and not expansions:
        ids = order_documents(document_db, question, ids)
    for doc in ids:
        snips.setdefault(doc,index.docs[doc]["text"])
    return ids,snips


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


def rerank(candidates, docs, snips, query, first, meter, adaptive=False, *, version=1, audit=None, visible_limit=None, snippet_chars=None, strategy="model"):
    agreement = len(set(first[:10]) & set(candidates[:10]))
    count, chars = (50, 260) if not adaptive else ((16, 160) if agreement >= 7 else (28, 210))
    if version in (2, 3):
        from ..memory_retrieval import passage
        count, chars = min(count,32), 520
        weights = dict.fromkeys(_tokens(query),1)
    if visible_limit is not None:count=visible_limit
    if snippet_chars is not None:chars=snippet_chars
    if type(count) is not int or not 1<=count<=50 or type(chars) is not int or not 80<=chars<=1200 or strategy not in {"model","fused"}:
        raise ValueError("Invalid rerank policy")
    visible = candidates[:count]
    pool = [{"id": d, "title": docs[d]["title"][:140],
             "snippet":passage(docs[d]["text"],weights,chars)[0] if version in (2, 3) else snips[d][:chars]} for d in visible]
    result = meter.call(
        "rerank", 'Select and order the most relevant up to 10 unique IDs from these candidates for this query. Return {"promote":[string IDs]}. Remaining candidates keep RRF order. Do not answer the scientific question.',
        {"query": query, "candidates": pool}, 450)
    order=result.get("promote") if isinstance(result,dict) else None
    def valid(values):
        return (isinstance(values,list) and 1<=len(values)<=min(10,len(visible))
                and all(isinstance(k,str) and k in visible for k in values) and len(set(values))==len(values))
    if audit is not None:
        audit.update(valid_first_pass=valid(order),visible=len(visible),repaired=False)
    if not valid(order) and version in (2, 3):
        if audit is not None:
            audit["invalid_promotions"]=order[:12] if isinstance(order,list) else None
        repair=meter.call("rerank.invalid_id_repair",
            'The previous ranking contained missing, repeated or unknown IDs. Return {"positions":[one-based integers]} '
            'in descending relevance, up to ten distinct positions from the given candidate list.',
            dict(query=query,invalid=order,candidates=[dict(position=i+1,**c) for i,c in enumerate(pool)]),450)
        positions=repair.get("positions") if isinstance(repair,dict) else None
        if isinstance(positions,list) and all(type(i) is int and 1<=i<=len(visible) for i in positions):
            order=[visible[i-1] for i in positions]
        if audit is not None:
            audit["repaired"]=valid(order)
    if not valid(order):
        raise ValueError("invalid_ranking")
    ranked = order + [d for d in candidates if d not in order]
    if audit is not None:
        from hashlib import sha256
        import json
        audit.update(candidate_ids=visible,model_order=order,strategy=strategy,snippet_chars=chars,
            snippet_sha256=sha256(json.dumps(pool,ensure_ascii=False,sort_keys=True).encode()).hexdigest())
    if strategy=="fused":
        origin={d:i for i,d in enumerate(candidates)};model_rank={d:i for i,d in enumerate(ranked)}
        ranked=sorted(candidates,key=lambda d:-(1/(30+origin[d])+1/(30+model_rank[d])))

    return ranked, [len(p["snippet"]) for p in pool]


def rank_queries(corpus, queries, meter, checkpoint=None, *, adaptive=False, version=None,
                 candidate_depth=100, candidate_channel="baseline", visible_limit=None, snippet_chars=None, strategy="model"):
    version = default_ranker_version() if version is None else version
    if version not in (1, 2, 3):
        raise ValueError("Unsupported retrieval ranker version")
    with document_index(corpus, version == 3) as doc_db:
        return _rank_queries(BM25(corpus), queries, meter, checkpoint, adaptive, version, doc_db,
                             candidate_depth, candidate_channel, visible_limit, snippet_chars, strategy)


def _rank_queries(index, queries, meter, checkpoint, adaptive, version, doc_db,
                  candidate_depth, candidate_channel, visible_limit, snippet_chars, strategy):
    rows = []
    for q in queries:
        started = time.monotonic()
        calls = len(meter.calls)
        tokens = meter.tokens
        first, snips = index.rank(q["question"])
        baseline = first
        if doc_db is not None:
            pool, _ = candidate_pool(index, q["question"], [], document_db=doc_db)
            baseline = pool[:50]
        row = dict(id=q["id"], question=q["question"], V0=baseline, ranker_version=version, retrievals=1)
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
            if version in (2, 3):
                pool, snips = candidate_pool(index, q["question"], row["expansions"], document_db=doc_db,
                                             depth=candidate_depth, channel=candidate_channel)
                row.update(candidate_ids=pool, candidate_depth=candidate_depth, candidate_channel=candidate_channel)
                candidates=pool[:50]
            else:
                ranks = [first]
                for text in row["expansions"]:
                    rank, extra = index.rank(text)
                    ranks.append(rank)
                    snips.update(extra)
                candidates = fuse(ranks)
            row.update(V1=candidates,ranker_version=version,retrievals=1+len(row["expansions"]))
            row["rerank_check"]={}
            row["V2"], row["snippet_chars"] = rerank(
                candidates,index.docs,snips,q["question"],first,meter,adaptive,version=version,
                audit=row["rerank_check"],visible_limit=visible_limit,snippet_chars=snippet_chars,strategy=strategy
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
    needs_document_index = protocol.get("ranker_version") == 3 or any(r.get("ranker_version") == 3 for r in ranks)
    with document_index(corpus, needs_document_index) as doc_db:
        _verify_rankings(index, queries, ranks, protocol, doc_db)
    return score(ranks, labels)


def _verify_rankings(index, queries, ranks, protocol, doc_db):
    for q, row in zip(queries, ranks):
        if q["id"] != row["id"] or q["question"] != row["question"]:
            raise ValueError("Frozen question mismatch")
        version = protocol.get("ranker_version", row.get("ranker_version", 1))
        if version not in (1, 2, 3) or (
            ("V1" in row or "ranker_version" in row or version == 3)
            and version != row.get("ranker_version", 1)
        ):
            raise ValueError("Frozen ranker version differs")
        if version == 3:
            baseline, _ = candidate_pool(index, q["question"], [], document_db=doc_db)
            first = baseline[:50]
        else:
            first = index.rank(q["question"])[0]
        if first != row["V0"]:
            raise ValueError("BM25 replay differs")
        if "V1" in row:
            ext = row["expansions"]
            if version in (2, 3):
                observed_depth = row.get("candidate_depth", 100)
                observed_channel = row.get("candidate_channel", "baseline")
                # Early v2 runs pinned the optional policy on each ranking row.
                depth = protocol.get("candidate_depth", observed_depth if version == 2 else 100)
                channel = protocol.get("candidate_channel", observed_channel if version == 2 else "baseline")
                if (depth, channel) != (observed_depth, observed_channel):
                    raise ValueError("Frozen candidate policy differs")
                expected, _ = candidate_pool(index, q["question"], ext, depth=depth, channel=channel,
                                             document_db=doc_db if version == 3 else None)
                if expected!=row.get("candidate_ids"):
                    raise ValueError("Candidate pool replay differs")
                expected=expected[:50]
            else:
                expected=fuse([first,*[index.rank(v)[0] for v in ext]])
            if len(ext) > 2 or row["V1"] != expected:
                raise ValueError("RRF replay differs")
