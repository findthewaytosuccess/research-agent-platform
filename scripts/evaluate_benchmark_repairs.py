"""Replay blind retrieval and cold-history cases against a specified checkout; score after inference."""

import argparse
import csv
from contextlib import nullcontext
import hashlib
import json
import random
import statistics
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8"
    )


def pick(ids, n):
    return sorted(
        ids,
        key=lambda x: hashlib.sha256(
            ("ReproProof-v2-holdout-20261127/" + x).encode()
        ).digest(),
    )[:n]


def prepare(source, out, campaign=None):
    import pyarrow.parquet as pq

    ds = source / "datasets"
    old = load(ds / "scifact-inputs.json")
    with (ds / "test.tsv").open(encoding="utf-8-sig") as stream:
        labels = {}
        for r in csv.DictReader(stream, delimiter="\t"):
            if float(r["score"]) > 0:
                labels.setdefault(r["query-id"], []).append(r["corpus-id"])
    old_s = {q["id"] for q in old}
    hold = pick(set(labels) - old_s, 40)
    confirm = sorted(
        set(labels) - old_s - set(hold),
        key=lambda x: hashlib.sha256(("ReproProof-v2-confirm/" + x).encode()).digest(),
    )[:40]
    query_map = {
        str(r["_id"]): r["text"]
        for r in pq.read_table(ds / "queries.parquet").to_pylist()
    }
    old_mem = load(ds / "longmem-inputs.json")
    mem_ids = {q["id"] for q in old_mem}
    all_mem = load(ds / "longmemeval_s_cleaned.json")
    new_mem = pick({q["question_id"] for q in all_mem} - mem_ids, 20)
    extra = load(campaign).get("memory_confirmation", []) if campaign else []
    if (mem_ids | set(new_mem)) & set(extra):
        raise ValueError("Fresh memory cohort overlaps earlier cases")
    selected = mem_ids | set(new_mem) | set(extra)
    memory, judges = {}, {}
    for q in all_mem:
        key = q["question_id"]
        if key not in selected:
            continue
        sessions = [
            dict(
                id=s,
                date=d,
                turns=[dict(role=t["role"], content=t["content"]) for t in turns],
            )
            for s, d, turns in zip(
                q["haystack_session_ids"], q["haystack_dates"], q["haystack_sessions"]
            )
        ]
        memory[key] = dict(
            id=key,
            question=q["question"],
            question_date=q["question_date"],
            sessions=sessions,
        )
        judges[key] = dict(
            answer=q["answer"],
            sessions=q["answer_session_ids"],
            question_type=q["question_type"],
            absent=key.endswith("_abs"),
        )
    original = {q["id"]: q for q in old_mem}
    memory.update(original)  # retain the first run's verbatim normalized inputs
    split = dict(
        scifact_old=sorted(old_s),
        scifact_holdout=hold,
        memory_old=sorted(mem_ids),
        memory_holdout=new_mem,
        memory_live=pick(mem_ids, 2) + pick(new_mem, 2),
        litqa_replay=[
            "5b3b7d05-9e54-445c-b374-d4c6b60923b4",
            "c33446f6-fbff-4186-8a51-28a17f68bd40",
        ],
    )
    if extra:
        split["memory_confirmation"] = extra
    split["scifact_confirmation"] = confirm
    split["memory_live"] = pick(mem_ids, 2) + pick(set(new_mem), 2)
    split_file = out / "split.json"
    if split_file.exists():
        frozen = load(split_file)
        if any(frozen[k] != v for k, v in split.items()):
            raise ValueError("Split differs from preregistration")
    else:
        save(split_file, split)
    cached = {
        q["id"]: q.get("expansions", []) for q in load(source / "scifact/rankings.json")
    }
    save(
        out / "inputs/scifact.json",
        [
            dict(id=i, question=query_map[i], cached_expansions=cached.get(i, []))
            for i in sorted(old_s) + hold + confirm
        ],
    )
    save(
        out / "judge/scifact.json",
        {k: labels[k] for k in old_s | set(hold) | set(confirm)},
    )
    for key in selected:
        save(out / "inputs/memory" / (key + ".json"), memory[key])
    save(out / "judge/memory.json", judges)
    print(
        "Prepared",
        len(old_s) + len(hold) + len(confirm),
        "retrieval and",
        len(memory),
        "memory cases.",
    )


def prepare_literature_cases(source, out, manifest):
    """Separately materialize blind solver inputs and answer keys from the public distribution."""
    import pyarrow.parquet as pq

    ids = set(load(manifest)["literature"])
    old = {v["id"] for v in load(source / "datasets/litqa-inputs.json")}
    if ids & old:
        raise ValueError("Confirmation literature overlaps original cases")
    inputs = []
    keys = {}
    for row in pq.read_table(
        source / "datasets/lit-official.parquet",
        columns=["id", "question", "ideal", "distractors"],
    ).to_pylist():
        key = str(row["id"])
        if key not in ids:
            continue
        unsure = "Insufficient information to answer the question"
        values = [*row["distractors"], row["ideal"], unsure]
        if len(set(values)) != len(values) or len(values) > 26:
            raise ValueError("Ambiguous choices")
        random.Random("ReproProof-public-confirmation/" + key).shuffle(values)
        inputs.append(
            dict(
                id=key,
                question=row["question"],
                choices=[f"({chr(65 + i)}) {v}" for i, v in enumerate(values)],
            )
        )
        keys[key] = dict(
            answer=chr(65 + values.index(row["ideal"])),
            unsure=chr(65 + values.index(unsure)),
        )
    if set(keys) != ids:
        raise ValueError("A confirmation case is missing")
    save(out / "inputs/litqa-confirmation.json", inputs)
    save(out / "judge/litqa-confirmation.json", keys)


def history_question(q):
    return (
        "Current question date: "
        + q["question_date"]
        + "\nAnswer the following question from the previous dialogue history. "
        "If the history does not contain the answer, say the information is insufficient.\n"
        + q["question"]
    )


def import_history(memory, store, q):
    chat = store.create("Public cold-history replay")["id"]
    lookup = {}
    occurrences = {}
    with memory.db(True) as db:
        for s in q["sessions"]:
            occurrence = occurrences.get(s["id"], 0)
            occurrences[s["id"]] = occurrence + 1
            stamp = s["date"].replace("/", "-").replace(" (", " ").split(" (")[0]
            # Match the supplied adapter's stable chronological prefix even for weekday annotations.
            import re

            date = re.search(r"(\d{4})[/-](\d\d)[/-](\d\d)", stamp)
            clock = re.search(r"(\d\d:\d\d)", stamp)
            if date:
                stamp = (
                    "-".join(date.groups())
                    + "T"
                    + (clock[1] if clock else "00:00")
                    + ":00+00:00"
                )
            for i, t in enumerate(s["turns"]):
                # Preserve first-occurrence IDs. Repeated public sessions still have distinct
                # dated turns, but resolve to the same canonical session when scored.
                name = q["id"] + "/" + s["id"] + "/" + str(i)
                if occurrence:
                    name += "/occurrence/" + str(occurrence)
                mid = uuid.uuid5(uuid.NAMESPACE_URL, name).hex
                # A retry in the same database gets a fresh, isolated cold chat.
                if db.execute("SELECT 1 FROM messages WHERE id=?", (mid,)).fetchone():
                    mid = uuid.uuid5(uuid.UUID(chat), name).hex
                lookup[mid] = s["id"]
                db.execute(
                    "INSERT INTO messages(id,chat_id,role,content,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                    (
                        mid,
                        chat,
                        t["role"],
                        "[Source session date: " + s["date"] + "]\n" + t["content"],
                        "{}",
                        stamp,
                        stamp,
                    ),
                )
    return chat, lookup


def run(source, out, arm):
    from reproproof.analyst import retrieval
    from reproproof.chat_store import ChatStore
    from reproproof.conversation_store import Memory

    runfolder = out / "predictions" / arm
    runfolder.mkdir(parents=True, exist_ok=False)
    corpus = load(source / "datasets/scifact-corpus.json")
    index = retrieval.BM25(corpus)
    results = {}
    document_order = arm != "before" and getattr(retrieval, "default_ranker_version", lambda: 1)() == 3
    with (retrieval.document_index(corpus) if document_order else nullcontext()) as doc_db:
        for q in load(out / "inputs/scifact.json"):
            first, _ = index.rank(q["question"], 100)
            if hasattr(retrieval, "candidate_pool") and arm != "before":
                ranked, _ = retrieval.candidate_pool(
                    index, q["question"], q["cached_expansions"], **({"document_db": doc_db} if doc_db is not None else {})
                )
            else:
                top = retrieval.fuse(
                    [first[:50], *[index.rank(t)[0] for t in q["cached_expansions"]]]
                )
                # The frozen ranker passed 50 candidates. The original-query depth-100 list is stored separately.
                ranked = top
            results[q["id"]] = dict(ranking=ranked, original100=first)
    save(runfolder / "retrieval.json", results)
    store = ChatStore(runfolder / "cold.sqlite")
    memory = Memory(store)
    recalled = {}
    for path in sorted((out / "inputs/memory").glob("*.json")):
        q = load(path)
        chat, lookup = import_history(memory, store, q)
        prompt = history_question(q)
        t, _ = memory.begin(chat, uuid.uuid4().hex, prompt, {"q": prompt})
        pack = memory.context(chat, t["user_id"], prompt, capacity=60500)
        recalled[q["id"]] = [
            {**v, "session_id": lookup[v["message_id"]]}
            for v in pack["recall"]
            if v["message_id"] in lookup
        ]
    save(runfolder / "memory.json", recalled)
    product = Path(retrieval.__file__).resolve().parents[2]
    modules = [
        "reproproof/analyst/retrieval.py",
        "reproproof/conversation_store.py",
        "reproproof/memory_retrieval.py",
    ]
    save(
        runfolder / "implementation.json",
        dict(
            product=str(product),
            python=sys.version,
            modules={
                path: hashlib.sha256((product / path).read_bytes()).hexdigest()
                for path in modules
                if (product / path).is_file()
            },
        ),
    )
    print(arm, len(results), len(recalled))


def paired(values):
    rng = random.Random(419)
    if not values:
        return {}
    draws = sorted(
        statistics.mean(rng.choices(values, k=len(values))) for _ in range(2000)
    )
    from math import comb
    up=sum(x>1e-10 for x in values);down=sum(x< -1e-10 for x in values)
    non_ties=up+down
    sign_p=min(1.0,2*sum(comb(non_ties,i) for i in range(min(up,down)+1))/2**non_ties) if non_ties else 1.0
    return dict(
        n=len(values),two_sided_sign_p=sign_p,
        delta=statistics.mean(values),
        bootstrap95=[draws[49], draws[1949]],
        improved=sum(x > 1e-10 for x in values),
        regressed=sum(x < -1e-10 for x in values),
    )


def score(out):
    from reproproof.analyst.retrieval import metrics

    split = load(out / "split.json")
    docs = load(out / "judge/scifact.json")
    memory = load(out / "judge/memory.json")
    report = {}
    for suite, file in (("scifact", "retrieval"), ("memory", "memory")):
        arms = {
            arm: load(out / "predictions" / arm / (file + ".json"))
            for arm in ("before", "after")
        }
        for group in (
            ("old", "holdout", "confirmation")
            if suite + "_confirmation" in split
            else ("old", "holdout")
        ):
            rows = []
            for key in split[suite + "_" + group]:
                row = {"id": key}
                for arm, records in arms.items():
                    if suite == "scifact":
                        r = records[key]["ranking"]
                        gold = set(docs[key])
                        row[arm] = dict(
                            ndcg10=metrics(r, list(gold))["ndcg10"],
                            recall50=len(set(r[:50]) & gold) / len(gold),
                            recall100=len(
                                set(
                                    r[:100]
                                    if arm == "after"
                                    else records[key]["original100"]
                                )
                                & gold
                            )
                            / len(gold),
                        )
                    else:
                        gold = set(memory[key]["sessions"])
                        if memory[key]["absent"] or not gold:
                            continue
                        seen = {v["session_id"] for v in records[key][:7]}
                        row[arm] = dict(
                            session_recall7=len(seen & gold) / len(gold),
                            complete7=float(gold <= seen),
                        )
                if "before" in row:
                    rows.append(row)
            measures = {}
            for name in rows[0]["before"]:
                measures[name] = dict(
                    before=statistics.mean(r["before"][name] for r in rows),
                    after=statistics.mean(r["after"][name] for r in rows),
                    **paired([r["after"][name] - r["before"][name] for r in rows]),
                )
            report[suite + "_" + group] = dict(
                measures=measures, rows=rows, task_count=len(split[suite + "_" + group])
            )
    save(out / "paired-results.json", report)
    print(json.dumps({k: v["measures"] for k, v in report.items()}, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=["prepare", "before", "after", "score"])
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--product-root", type=Path, default=ROOT)
    p.add_argument(
        "--campaign",
        type=Path,
        help="Freeze supplementary cohorts from the supplied public-case manifest",
    )
    a = p.parse_args()
    if not (a.product_root / "reproproof" / "conversation_store.py").is_file():
        p.error("The selected product checkout is missing")
    sys.path.insert(0, str(a.product_root.resolve()))
    if a.stage == "prepare":
        prepare(a.source, a.out, a.campaign)
        if a.campaign:
            prepare_literature_cases(a.source, a.out, a.campaign)
    elif a.stage == "score":
        score(a.out)
    else:
        run(a.source, a.out, a.stage)
