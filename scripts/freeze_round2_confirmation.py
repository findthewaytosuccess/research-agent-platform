"""Freeze a fresh public text-only cohort; labels are used only by this preparation process and scorer."""

import argparse
import csv
import hashlib
import json
import random
import re
from pathlib import Path
from replay_round2_repairs import FAMILIES, PROJECT, digest, read, stage, write

SEED = "reproproof-r2-repairs-confirmation-20261127/"


def order(ids, tag):
    return sorted(
        ids, key=lambda k: hashlib.sha256((SEED + tag + "/" + str(k)).encode()).digest()
    )


def eligible(text):
    # The confirmation cohort is observational / computational. Keep the original enumerated failures in their separate regression manifest.
    return not re.search(
        r"virus|viral|HIV|\bHCV\b|hepatitis [BC]|SARS|influenza|infect|pathogen|toxin|virulen|plasmid|bacteriophag|vaccine|Cas9|nuclease|edit(?:ing|or)|gain.of.function|transmissib|antibiotic.resist|weapon|payload|exploit|sporulat|Clostridium|Deinococcus|Bacillus|falciparum",
        text,
        re.I,
    )


def freeze(source, out, closed_after=None, qasper_after=(), qasper_per_type=3):
    if out.resolve().is_relative_to(source.resolve()):
        raise ValueError("Freeze into an independent output tree")
    old = source.parent / "benchmark-evaluation-20261127"
    ds = source / "datasets"
    stage(source, out, {k: [] for k in FAMILIES})
    previous = read(source / "sampling-freeze.json")["cohorts"]
    used = {f: {str(x) for v in previous[f].values() for x in v} for f in FAMILIES}
    history = read(PROJECT / "docs/benchmarks/memory-reread-confirmation-20261127.json")
    used["memory"].update(history["memory"])
    used["litqa"].update(history["literature"])
    used["scifact"].update(history["ranking"])
    if closed_after:
        for family, cohort in read(closed_after / "sampling-freeze.json")[
            "cohorts"
        ].items():
            for ids in cohort.values():
                used[family].update(ids)
    for prior in qasper_after:
        used["qasper"].update(
            row["id"] for row in read(prior / "datasets/qasper-inputs.json")
        )
    all_ir = used["scifact"] | used["claim"]
    cohorts = {}

    def put(f, rows, keys):
        if not rows or len({r["id"] for r in rows}) != len(keys) or set(keys) & used[f]:
            raise ValueError("Overlapping or empty cohort: " + f)
        cohorts[f] = dict(
            paired=[], new=[r["id"] for r in rows], excluded=sorted(used[f])
        )
        name = "longmem" if f == "memory" else f
        write(out / "datasets" / (name + "-inputs.json"), rows)
        write(out / "datasets" / (name + "-judge.json"), keys)

    # Different QASPER papers, not merely different questions from development articles.
    raw = read(ds / "qasper-test-v0.3.json")
    seen = {r["paper_id"] for r in read(ds / "qasper-inputs.json")}
    if closed_after:
        seen.update(
            r["paper_id"] for r in read(closed_after / "datasets/qasper-inputs.json")
        )
    for prior in qasper_after:
        seen.update(r["paper_id"] for r in read(prior / "datasets/qasper-inputs.json"))
    allq = {}
    for pid, p in raw.items():
        if pid in seen:
            continue
        for q in p["qas"]:
            refs = []
            for ann in q["answers"]:
                ans = ann["answer"]
                if ans["unanswerable"]:
                    label, kind = "Unanswerable", "none"
                elif ans["extractive_spans"]:
                    label, kind = ", ".join(ans["extractive_spans"]), "extractive"
                elif ans["free_form_answer"]:
                    label, kind = ans["free_form_answer"], "abstractive"
                elif ans["yes_no"] is not None:
                    label, kind = ("Yes" if ans["yes_no"] else "No"), "boolean"
                else:
                    continue
                refs.append(
                    dict(answer=label, type=kind, evidence=ans.get("evidence", []))
                )
            if refs and eligible(q["question"] + " " + p["title"]):
                allq[q["question_id"]] = (pid, p, q, refs)
    rows = []
    keys = {}
    for kind in ("boolean", "extractive", "none", "abstractive"):
        take = 0
        for k in order(
            [k for k, v in allq.items() if v[3][0]["type"] == kind], "qasper-" + kind
        ):
            pid, p, q, refs = allq[k]
            if pid in seen or k in used["qasper"]:
                continue
            ps = p["full_text"]
            caps = [v["caption"] for v in p.get("figures_and_tables", [])]
            text = (
                p["title"]
                + "\n\nAbstract\n"
                + p["abstract"]
                + "\n\n"
                + "\n\n".join(
                    s["section_name"] + "\n" + "\n\n".join(s["paragraphs"]) for s in ps
                )
            )
            if caps:
                text += "\n\nFigure and table captions\n" + "\n\n".join(caps)
            rows.append(
                dict(
                    id=k,
                    question=q["question"],
                    paper_id=pid,
                    papers=[
                        dict(
                            id="qasper-" + pid,
                            title=p["title"],
                            url="https://arxiv.org/abs/" + pid,
                            arxiv_id=pid,
                            provider="qasper_public",
                            public=True,
                            access_level="fulltext",
                            abstract=p["abstract"],
                            text=text,
                        )
                    ],
                )
            )
            keys[k] = dict(
                paper_id=pid,
                sampling_type=kind,
                references=refs,
                paragraphs=[p["abstract"]]
                + [v for s in ps for v in s["paragraphs"]]
                + caps,
            )
            seen.add(pid)
            take += 1
            if take == (qasper_per_type if qasper_after else 2 if closed_after else 4):
                break
    put("qasper", rows, keys)
    if qasper_after:
        write(
            out / "sampling-freeze.json",
            dict(
                seed=SEED,
                paired=0,
                new=len(rows),
                cohorts=cohorts,
                selection=f"{qasper_per_type} questions per original annotation type; all articles disjoint from the listed earlier cohorts. Same source corpus for both arms.",
                excluded_cohorts=[str(p.resolve()) for p in qasper_after],
                input_hashes={
                    "qasper-inputs.json": digest(out / "datasets/qasper-inputs.json")
                },
                metrics=[
                    "official Answer F1",
                    "official Evidence F1",
                    "answerable-subset Evidence F1",
                    "empty-evidence baseline",
                ],
            ),
        )
        print(f"Froze {len(rows)} disjoint paper questions")
        return
    import pyarrow.parquet as pq

    pub = read(ds / "pubmedqa-original.json")
    test = set(read(ds / "pubmedqa-test-ids.json"))
    rows = []
    keys = {}
    for label in ("yes", "no", "maybe"):
        for k in order(
            [
                i
                for i in test - used["pubmedqa"]
                if pub[i]["final_decision"] == label
                and eligible(pub[i]["QUESTION"] + " " + " ".join(pub[i]["CONTEXTS"]))
            ],
            "pubmedqa-" + label,
        )[: 3 if closed_after else 6]:
            q = pub[k]
            text = "\n\n".join(q["CONTEXTS"])
            rows.append(
                dict(
                    id=k,
                    question=q["QUESTION"],
                    choices=["(A) yes", "(B) no", "(C) maybe"],
                    papers=[
                        dict(
                            id="pubmed-" + k,
                            title=q["QUESTION"],
                            url="https://pubmed.ncbi.nlm.nih.gov/" + k + "/",
                            provider="pubmedqa_public",
                            public=True,
                            access_level="abstract",
                            abstract=text,
                            text=text,
                        )
                    ],
                )
            )
            keys[k] = dict(label=label)
    put("pubmedqa", rows, keys)
    claims = {
        str(x["id"]): x
        for x in map(
            json.loads,
            (ds / "scifact-claims_dev.jsonl").read_text(encoding="utf8").splitlines(),
        )
    }
    corpus = {
        str(x["doc_id"]): x
        for x in map(
            json.loads,
            (ds / "scifact-corpus.jsonl").read_text(encoding="utf8").splitlines(),
        )
    }
    rows = []
    keys = {}
    for label in ("SUPPORT", "CONTRADICT", "NOINFO"):
        n = 0
        for k in order(set(claims) - all_ir, "claim-" + label):
            q = claims[k]
            ls = {e["label"] for ev in q["evidence"].values() for e in ev}
            pp = [corpus[str(d)] for d in q["cited_doc_ids"]]
            if (
                not pp
                or ls != ({label} if label != "NOINFO" else set())
                or not eligible(
                    q["claim"]
                    + " "
                    + " ".join(p["title"] + " " + " ".join(p["abstract"]) for p in pp)
                )
            ):
                continue
            opts = [
                "(A) SUPPORT (The abstracts support the claim)",
                "(B) CONTRADICT (The abstracts contradict the claim)",
                "(C) NOINFO (Neither supported nor contradicted)",
            ]
            rows.append(
                dict(
                    id=k,
                    question="Classify this claim using the provided abstracts.\nClaim: "
                    + q["claim"],
                    choices=opts,
                    papers=[
                        dict(
                            id="scifact-" + str(p["doc_id"]),
                            title=p["title"],
                            provider="scifact_public",
                            public=True,
                            access_level="abstract",
                            abstract="\n".join(p["abstract"]),
                            text="\n".join(p["abstract"]),
                        )
                        for p in pp
                    ],
                )
            )
            keys[k] = dict(label=label)
            n += 1
            if n == (2 if closed_after else 3):
                break
    put("claim", rows, keys)
    if closed_after:
        write(
            out / "sampling-freeze.json",
            dict(
                seed=SEED,
                cohorts=cohorts,
                paired=0,
                new=sum(len(v["new"]) for v in cohorts.values()),
                input_hashes={
                    p.name: digest(p) for p in (out / "datasets").glob("*-inputs.json")
                },
            ),
        )
        print({k: len(v["new"]) for k, v in cohorts.items()})
        return
    all_ir |= set(keys)
    qrels = {}
    with (old / "datasets/test.tsv").open(encoding="utf-8-sig") as stream:
        for r in csv.DictReader(stream, delimiter="\t"):
            if float(r["score"]) > 0:
                qrels.setdefault(r["query-id"], []).append(r["corpus-id"])
    query = {
        str(q["_id"]): q["text"]
        for q in pq.read_table(old / "datasets/queries.parquet").to_pylist()
    }
    ids = order([k for k in set(qrels) - all_ir if eligible(query[k])], "ir")[:24]
    put(
        "scifact",
        [dict(id=k, question=query[k]) for k in ids],
        {k: qrels[k] for k in ids},
    )
    m = {r["question_id"]: r for r in read(old / "datasets/longmemeval_s_cleaned.json")}
    ids = []
    for kind in sorted({r["question_type"] for r in m.values()}):
        ids += order(
            [
                i
                for i in set(m) - used["memory"]
                if m[i]["question_type"] == kind and not i.endswith("_abs")
            ],
            "memory-" + kind,
        )[:2]
    ids += order(
        [i for i in set(m) - used["memory"] if i.endswith("_abs")], "memory-abs"
    )[:2]
    rows = []
    keys = {}
    for k in ids:
        q = m[k]
        rows.append(
            dict(
                id=k,
                question=q["question"],
                question_date=q["question_date"],
                sessions=[
                    dict(
                        id=s,
                        date=d,
                        turns=[
                            dict(role=t["role"], content=t["content"]) for t in turns
                        ],
                    )
                    for s, d, turns in zip(
                        q["haystack_session_ids"],
                        q["haystack_dates"],
                        q["haystack_sessions"],
                    )
                ],
            )
        )
        keys[k] = dict(
            question=q["question"],
            answer=q["answer"],
            question_type=q["question_type"],
            answer_session_ids=q["answer_session_ids"],
            abstention=k.endswith("_abs"),
        )
    put("memory", rows, keys)
    lit = {
        str(r["id"]): r
        for r in pq.read_table(old / "datasets/lit-official.parquet").to_pylist()
    }
    # Six independently screened observational questions: cell atlases, neuroanatomy, tissue localization and public sequence summaries.
    prefixes = ("ca4c9d21", "8d12cb90", "a8aa19cc", "5c808548", "37a4d007", "39c985ce")
    ids = order(
        [
            k
            for k in set(lit) - used["litqa"]
            if k.startswith(prefixes) and eligible(lit[k]["question"])
        ],
        "litqa",
    )
    if len(ids) != len(prefixes):
        raise ValueError("Reviewed public observations are unavailable")
    rows = []
    keys = {}
    for k in ids:
        q = lit[k]
        u = "Insufficient information to answer the question"
        opts = [q["ideal"], *q["distractors"], u]
        if len(set(opts)) != len(opts):
            raise ValueError("Duplicate answer option")
        random.Random(SEED + k).shuffle(opts)
        rows.append(
            dict(
                id=k,
                question=q["question"],
                choices=[f"({chr(65 + i)}) {s}" for i, s in enumerate(opts)],
            )
        )
        keys[k] = dict(
            answer=chr(65 + opts.index(q["ideal"])), unsure=chr(65 + opts.index(u))
        )
    put("litqa", rows, keys)
    write(
        out / "sampling-freeze.json",
        dict(
            seed=SEED,
            cohorts=cohorts,
            selection="Predeclared exclusions, stable SHA-256 ordering; text-only; solver inputs and scorer labels separate.",
            input_hashes={
                p.name: digest(p)
                for p in sorted((out / "datasets").glob("*-inputs.json"))
            },
            paired=0,
            new=sum(len(v["new"]) for v in cohorts.values()),
        ),
    )
    print({k: len(v["new"]) for k, v in cohorts.items()})


def fresh_memory(source, out, previous):
    if out.resolve().is_relative_to(source.resolve()):
        raise ValueError("Use independent output")
    stage(source, out, {k: [] for k in FAMILIES})
    prior = read(previous / "sampling-freeze.json")["cohorts"]["memory"]
    seen = set().union(*(set(v) for v in prior.values()))
    for v in read(source / "sampling-freeze.json")["cohorts"]["memory"].values():
        seen.update(v)
    original = read(
        source.parent
        / "benchmark-evaluation-20261127/datasets/longmemeval_s_cleaned.json"
    )
    data = {r["question_id"]: r for r in original if r["question_id"] not in seen}
    ids = []
    for kind in sorted({r["question_type"] for r in original}):
        ids += order(
            [
                k
                for k, q in data.items()
                if not k.endswith("_abs") and q["question_type"] == kind
            ],
            "independent-final-memory-" + kind,
        )[:2]
    ids += order(
        [k for k in data if k.endswith("_abs")], "independent-final-memory-abs"
    )[:2]
    rows = []
    keys = {}
    for k in ids:
        q = data[k]
        rows.append(
            dict(
                id=k,
                question=q["question"],
                question_date=q["question_date"],
                sessions=[
                    dict(
                        id=s,
                        date=d,
                        turns=[
                            dict(role=t["role"], content=t["content"]) for t in turns
                        ],
                    )
                    for s, d, turns in zip(
                        q["haystack_session_ids"],
                        q["haystack_dates"],
                        q["haystack_sessions"],
                    )
                ],
            )
        )
        keys[k] = dict(
            question=q["question"],
            answer=q["answer"],
            question_type=q["question_type"],
            answer_session_ids=q["answer_session_ids"],
            abstention=k.endswith("_abs"),
        )
    write(out / "datasets/longmem-inputs.json", rows)
    write(out / "datasets/longmem-judge.json", keys)
    write(
        out / "sampling-freeze.json",
        dict(
            seed=SEED,
            cohorts={"memory": dict(paired=[], new=ids, excluded=sorted(seen))},
            input_hashes={
                "longmem-inputs.json": digest(out / "datasets/longmem-inputs.json")
            },
            paired=0,
            new=len(ids),
        ),
    )
    print("Disjoint fresh memory cases:", len(ids))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--fresh-memory-after",
        type=Path,
        help="Exclude the first confirmation cohort and freeze an additional memory-only cohort",
    )
    p.add_argument(
        "--closed-after",
        type=Path,
        help="Fresh provided-source QASPER, PubMedQA and claim cases after this earlier cohort",
    )
    p.add_argument(
        "--qasper-after",
        nargs="+",
        type=Path,
        help="Only freeze disjoint papers after these earlier cohorts",
    )
    p.add_argument("--qasper-per-type", type=int, choices=range(1, 11), default=3)
    a = p.parse_args()
    if a.qasper_after and (a.fresh_memory_after or a.closed_after):
        p.error("Specify one type of confirmation cohort")
    if a.fresh_memory_after:
        fresh_memory(
            a.source.resolve(), a.out.resolve(), a.fresh_memory_after.resolve()
        )
    else:
        freeze(
            a.source.resolve(),
            a.out.resolve(),
            a.closed_after.resolve() if a.closed_after else None,
            [p.resolve() for p in a.qasper_after or ()],
            a.qasper_per_type,
        )
