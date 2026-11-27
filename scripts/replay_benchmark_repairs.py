"""Bounded DeepSeek probes on the preregistered public subset. Preserve the first result of every case."""

import argparse
import json
import os
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

from evaluate_benchmark_repairs import (
    ROOT,
    history_question,
    import_history,
    load,
    save,
)


class LiveBudget:
    """Reserve before dispatch, keep an unresolved reservation after interruption."""

    def __init__(self, root, limit):
        self.path = root / "usage.sqlite"
        self.limit = limit
        self.owner = "setup"
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,owner TEXT,model TEXT,reserved INTEGER,charged INTEGER,basis TEXT,error TEXT)"
            )
            db.commit()

    def install(self):
        import reproproof.planner as planner

        original = planner._live_client

        def factory(provider, **options):
            model, native = original(provider, **options)

            def respond(messages):
                reservation = (
                    len(json.dumps(messages, ensure_ascii=False).encode())
                    + 1024
                    + options.get("max_tokens", 1200)
                )
                key = uuid.uuid4().hex
                with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    used = db.execute(
                        "SELECT COALESCE(SUM(COALESCE(charged,reserved)),0) FROM calls"
                    ).fetchone()[0]
                    if self.limit is not None and used + reservation > self.limit:
                        raise ValueError("Evaluation ceiling reached before dispatch")
                    db.execute(
                        "INSERT INTO calls VALUES(?,?,?,?,NULL,'reserved',NULL)",
                        (key, self.owner, model, reservation),
                    )
                before = len(native.calls)
                error = None
                try:
                    return native(messages)
                except Exception as e:
                    error = type(e).__name__
                    raise
                finally:
                    rec = native.calls[-1] if len(native.calls) > before else {}
                    usage = rec.get("usage") or {}
                    actual = usage.get("total_tokens")
                    if not isinstance(actual, int) and all(
                        isinstance(usage.get(k), int)
                        for k in ("prompt_tokens", "completion_tokens")
                    ):
                        actual = usage["prompt_tokens"] + usage["completion_tokens"]
                    known = isinstance(actual, int) and actual >= 0
                    with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
                        db.execute(
                            "UPDATE calls SET charged=?,basis=?,error=? WHERE id=?",
                            (
                                actual if known else reservation,
                                "provider" if known else "upper_bound",
                                error,
                                key,
                            ),
                        )

            respond.calls = native.calls
            return model, respond

        planner._live_client = factory

    def summary(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            calls = [
                dict(x)
                for x in db.execute(
                    "SELECT owner,model,reserved,charged,basis,error FROM calls"
                )
            ]
        return dict(
            limit=self.limit,
            calls=calls,
            charged=sum(
                x["charged"] if x["charged"] is not None else x["reserved"]
                for x in calls
            ),
        )


UPSTREAM_RUBRIC_SHA256 = (
    "ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251"
)


def upstream_rubric(source):
    """Load only the public evaluator's pinned, pure prompt-formatting function."""
    import ast, hashlib

    raw = (source / "sources/longmemeval-evaluate_qa.py").read_bytes()
    if hashlib.sha256(raw).hexdigest() != UPSTREAM_RUBRIC_SHA256:
        raise ValueError("LongMemEval rubric file differs")
    fn = next(
        n
        for n in ast.parse(raw).body
        if isinstance(n, ast.FunctionDef) and n.name == "get_anscheck_prompt"
    )
    namespace = {}
    exec(
        compile(
            ast.Module(body=[fn], type_ignores=[]),
            "official_longmemeval_rubric",
            "exec",
        ),
        namespace,
    )
    return namespace["get_anscheck_prompt"]


def summarize(source, out, tag):
    from reproproof.literature_answer import options, score_choices
    from reproproof.analyst.retrieval import metrics

    live = out / "live"
    split = load(out / "split.json")
    labels = load(source / "datasets/litqa-judge.json")
    questions = {r["id"]: r for r in load(source / "datasets/litqa-inputs.json")}
    report = {"literature": {}, "memory": [], "ranking": {}, "controls": {}}
    for entry in ("harness", "default"):
        rows = []
        for i in split["litqa_replay"]:
            path = live / (
                ("" if tag == "initial" else tag + "-") + entry + "-" + i + ".json"
            )
            run = load(path) if path.exists() else {"error": "not_run"}
            choices = options("\n".join(questions[i]["choices"]))
            rows.append(
                dict(
                    id=i,
                    options=choices,
                    gold=labels[i]["answer"],
                    decision=run.get("decision")
                    or dict(stance="invalid", choice=None, text=""),
                    funnel=run.get("evidence_funnel"),
                    error=run.get("error"),
                    receipt=str(path),
                )
            )
        report["literature"][entry] = dict(metrics=score_choices(rows), rows=rows)
    for i in split["memory_live"]:
        result = live / ("judge-" + i + ".json")
        grade = load(result) if result.exists() else {}
        report["memory"].append(
            dict(
                id=i,
                group="holdout" if i in split["memory_holdout"] else "original",
                label=grade.get("verdict", {}).get("label", "ungraded"),
                grader="same-model final-position diagnostic",
            )
        )
    goals = load(out / "judge/scifact.json")
    for i in (split["scifact_holdout"][0], split["scifact_holdout"][3]):
        for v in (1, 2):
            key = f"ranking-{i}-v{v}"
            path = live / (key + ".json")
            rank = load(path) if path.exists() else {}
            report["ranking"][key] = {
                method: metrics(rank.get(method, []), goals[i])
                for method in ("V0", "V1", "V2")
            }
            report["ranking"][key]["error"] = rank.get("error") or (
                "not_run" if not path.exists() else None
            )
    for key in ("provided-control", "open-control"):
        path = live / (key + ".json")
        report["controls"][key] = load(path) if path.exists() else {"status": "not_run"}
    report["budget"] = LiveBudget(live, split.get("online_limit", 100000)).summary()
    save(live / ("summary-" + tag + ".json"), report)
    print(live / ("summary-" + tag + ".json"))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument(
        "--suite",
        choices=(
            "literature",
            "memory",
            "ranking",
            "judge",
            "control",
            "summary",
            "direct",
        ),
        required=True,
    )
    p.add_argument(
        "--tag", choices=("initial", "refined", "candidates"), default="initial"
    )
    p.add_argument(
        "--campaign",
        type=Path,
        help="Frozen public-case manifest for a larger confirmation run",
    )
    p.add_argument("--case-id", help=argparse.SUPPRESS)
    p.add_argument(
        "--retry-errors",
        action="store_true",
        help="Retry only failed receipts, preserving each earlier attempt",
    )
    p.add_argument("--workers", type=int, default=4)
    p.add_argument(
        "--token-ceiling",
        type=int,
        help="Optional cumulative ceiling for this evaluation ledger",
    )
    a = p.parse_args()
    if not 1 <= a.workers <= 8 or (
        a.token_ceiling is not None and a.token_ceiling <= 0
    ):
        p.error("Use 1–8 workers and a positive optional ceiling")
    campaign = load(a.campaign) if a.campaign else None
    if campaign and a.suite in {"literature", "ranking", "memory", "judge", "direct"}:
        ids = campaign[
            {"judge": "memory", "direct": "literature"}.get(a.suite, a.suite)
        ]
        if not a.case_id:
            import subprocess
            from concurrent.futures import ThreadPoolExecutor

            def run_case(key):
                return subprocess.run(
                    [
                        sys.executable,
                        "-X",
                        "utf8",
                        __file__,
                        *sys.argv[1:],
                        "--case-id",
                        key,
                    ]
                ).returncode

            with ThreadPoolExecutor(max_workers=a.workers) as workers:
                codes = list(workers.map(run_case, ids))
            if any(codes):
                raise SystemExit(1)
            return
        if a.case_id not in ids:
            p.error("Case is outside the frozen cohort")
    if a.suite == "summary":
        sys.path.insert(0, str(ROOT))
        return summarize(a.source, a.out, a.tag)
    os.environ.update(
        REPROPROOF_NO_LOCAL_MODELS="1",
        HF_HUB_OFFLINE="1",
        REPROPROOF_CHAT_BACKEND="sqlite",
        CUDA_VISIBLE_DEVICES="-1",
    )
    sys.path.insert(0, str(ROOT))
    if not (os.getenv("DEEPSEEK_APIKEY") or os.getenv("DEEPSEEK_API_KEY")):
        p.error("A configured DeepSeek API account is required")
    from reproproof.analyst.model import Meter
    from reproproof.analyst.service import start_research
    from reproproof.agent import run_agent
    from reproproof.web import Workbench
    from reproproof.analyst import retrieval
    from reproproof.planner import live_client

    split = load(a.out / "split.json")
    target = a.out / "live"
    target.mkdir(exist_ok=True)
    budget = LiveBudget(
        target,
        a.token_ceiling
        if a.token_ceiling is not None or campaign
        else split.get("online_limit", 100000),
    )
    budget.install()

    def attempt(name, fn):
        path = target / (name + ".json")
        if path.exists():
            previous = load(path)
            if not (a.retry_errors and previous.get("error")):
                return
            save(
                target / "attempts" / (name + "-" + uuid.uuid4().hex + ".json"),
                previous,
            )
        started = time.monotonic()
        budget.owner = name
        try:
            data = fn()
        except Exception as exc:
            data = dict(error=type(exc).__name__, reason=str(exc)[:350])
        data["seconds"] = round(time.monotonic() - started, 3)
        save(path, data)
        print(
            name,
            data.get("goal_status", data.get("status", data.get("error", "recorded"))),
            budget.summary()["charged"],
            flush=True,
        )

    if a.suite == "direct":
        from reproproof.literature_answer import options

        path = (
            a.out / "inputs/litqa-confirmation.json"
            if campaign
            else a.source / "datasets/litqa-inputs.json"
        )
        items = {item["id"]: item for item in load(path)}
        for i in [a.case_id] if campaign else split["litqa_replay"]:

            def direct():
                item = items[i]
                opts = options("\n".join(item["choices"]))
                _, call = live_client(
                    "deepseek", max_tokens=400, thinking=False, temperature=0
                )
                value = call(
                    [
                        {
                            "role": "system",
                            "content": 'Answer the multiple-choice question from your knowledge. Return {choice:"one offered letter"}. Use the insufficient-information option if you cannot answer.',
                        },
                        {
                            "role": "user",
                            "content": json.dumps(item, ensure_ascii=False),
                        },
                    ]
                )
                choice = value.get("choice")
                valid = isinstance(choice, str) and choice in opts
                return dict(
                    choice=choice,
                    stance="answered" if valid else "invalid",
                    text=f"Final answer: {choice}" if valid else "",
                )

            attempt("direct-" + i, direct)
    elif a.suite == "literature":
        input_file = (
            a.out / "inputs/litqa-confirmation.json"
            if campaign
            else a.source / "datasets/litqa-inputs.json"
        )
        items = {i["id"]: i for i in load(input_file)}
        for i in [a.case_id] if campaign else split["litqa_replay"]:
            item = items[i]
            q = (
                "Answer this scientific literature multiple-choice question using public literature. Do not execute experiments. Give the final letter.\n"
                + item["question"]
                + "\n"
                + "\n".join(item["choices"])
            )
            for entry in ("harness", "default"):
                name = ("" if a.tag == "initial" else a.tag + "-") + entry + "-" + i

                def paper():
                    if entry == "default":
                        s = run_agent(
                            q,
                            target / (name + "-work"),
                            provider="deepseek",
                            network=True,
                            embedding="lexical",
                            max_actions=6,
                            max_experiments=0,
                            paper_limit=4,
                        )
                    else:
                        s = start_research(
                            dict(
                                question=q,
                                mode="harness",
                                model_profile="deepseek",
                                corpus_mode="online",
                                materials=[],
                                budget=dict(
                                    model_calls=28 if campaign else 12,
                                    total_tokens=110000 if campaign else 32000,
                                    wall_time_seconds=480 if campaign else 210,
                                    search_requests=18 if campaign else 8,
                                    papers_to_read=10 if campaign else 4,
                                ),
                            ),
                            target / (name + "-work"),
                        )
                    return {
                        k: s.get(k)
                        for k in (
                            "status",
                            "workflow_status",
                            "goal_status",
                            "evidence_funnel",
                            "decision",
                            "report",
                            "harness",
                            "errors",
                            "search_providers",
                            "stop_reason",
                        )
                    }

                attempt(name, paper)
    elif a.suite == "control":
        from reproproof.analyst.service import start_research
        from reproproof.library import LiteratureLibrary
        from urllib.request import urlopen, Request
        import html, re

        q = "According to the LongMemEval paper, how many questions were curated for the benchmark?\n(A) 50\n(B) 500\n(C) 5,000\n(D) Insufficient information to answer the question"

        def provided():
            folder = target / "provided-control-work"
            folder.mkdir(exist_ok=True)
            url = "https://arxiv.org/abs/2410.10813"
            with urlopen(
                Request(url, headers={"User-Agent": "ReproProof research evaluation"}),
                timeout=25,
            ) as response:
                page = response.read(500000).decode("utf8")
            match = re.search(
                r'<blockquote[^>]+class="abstract[^"]*"[^>]*>(.*?)</blockquote>',
                page,
                re.S,
            )
            if not match:
                raise ValueError("Public paper abstract unavailable")
            body = html.unescape(re.sub(r"<[^>]+>", " ", match[1])).strip()
            with LiteratureLibrary(folder / "library.sqlite") as lib:
                paper = lib.ingest(
                    [
                        dict(
                            title="LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory",
                            provider="arxiv",
                            arxiv_id="2410.10813",
                            url=url,
                            public=True,
                            access_level="abstract",
                            abstract=body,
                        )
                    ]
                )["paper_ids"][0]
            state = start_research(
                dict(
                    question=q,
                    mode="harness",
                    model_profile="deepseek",
                    corpus_mode="provided",
                    materials=["library:" + paper],
                    budget=dict(
                        model_calls=8, total_tokens=24000, wall_time_seconds=150
                    ),
                ),
                folder,
            )
            return {
                k: state.get(k)
                for k in (
                    "status",
                    "workflow_status",
                    "goal_status",
                    "evidence_funnel",
                    "decision",
                    "report",
                    "errors",
                )
            }

        attempt("provided-control", provided)

        def open_search():
            state = start_research(
                dict(
                    question=q,
                    mode="harness",
                    model_profile="deepseek",
                    corpus_mode="online",
                    materials=[],
                    budget=dict(
                        model_calls=10,
                        total_tokens=24000,
                        search_requests=6,
                        papers_to_read=3,
                        wall_time_seconds=150,
                    ),
                ),
                target / "open-control-work",
            )
            return {
                k: state.get(k)
                for k in (
                    "status",
                    "workflow_status",
                    "goal_status",
                    "evidence_funnel",
                    "decision",
                    "harness",
                    "report",
                    "errors",
                )
            }

        attempt("open-control", open_search)
    elif a.suite == "memory":
        for i in (
            [a.case_id]
            if campaign
            else split.get("memory_live", split["memory_holdout"][:2])
        ):

            def memory():
                q = load(a.out / "inputs/memory" / (i + ".json"))
                work = Workbench(ROOT, target / ("memory-" + i + "-work"))
                try:
                    chat, lookup = import_history(
                        work.conversation.mem, work.chat_store, q
                    )
                    reply = work.conversation.turn(
                        dict(
                            chat_id=chat,
                            request_id=uuid.uuid4().hex,
                            question=history_question(q),
                            provider="deepseek",
                            mode="agent",
                            sources=[],
                            cases=[],
                            max_actions=2,
                            max_experiments=0,
                            network=False,
                            embedding="lexical",
                        )
                    )
                    proof = reply.get("evidence") or {}
                    return dict(
                        action=reply["action"],
                        reply=reply["reply"],
                        evidence=proof,
                        source_sessions=sorted(
                            {
                                lookup[x["message_id"]]
                                for x in proof.get("sources", [])
                                if x.get("message_id") in lookup
                            }
                        ),
                    )
                finally:
                    work.close()

            attempt("memory-" + i, memory)
    elif a.suite == "ranking":
        corpus = load(a.source / "datasets/scifact-corpus.json")
        questions = {q["id"]: q for q in load(a.out / "inputs/scifact.json")}
        for i in (
            [a.case_id]
            if campaign
            else (split["scifact_holdout"][0], split["scifact_holdout"][3])
        ):
            for version in (1, 2):
                if a.tag != "initial" and version == 1:
                    continue

                def ranking():
                    m = Meter(
                        "deepseek",
                        dict(model_calls=5, total_tokens=32000, wall_time_seconds=120),
                    )
                    if campaign and version == 2:
                        original = load(target / f"ranking-{i}-v1.json")
                        if "V1" not in original:
                            raise ValueError("No paired expansion available")
                        index = retrieval.BM25(corpus)
                        q = questions[i]["question"]
                        candidates, snips = retrieval.candidate_pool(
                            index, q, original["expansions"]
                        )
                        order, lengths = retrieval.rerank(
                            candidates[:50],
                            index.docs,
                            snips,
                            q,
                            original["V0"],
                            m,
                            version=2,
                        )
                        return dict(
                            id=i,
                            V0=original["V0"],
                            V1=candidates[:50],
                            V2=order,
                            candidate_ids=candidates,
                            expansions=original["expansions"],
                            snippet_chars=lengths,
                            provider_usage=m.summary(),
                        )
                    row = retrieval.rank_queries(
                        corpus,
                        [dict(id=i, question=questions[i]["question"])],
                        m,
                        version=version,
                    )[0]
                    return {**row, "provider_usage": m.summary()}

                attempt(
                    ("" if a.tag == "initial" else a.tag + "-")
                    + f"ranking-{i}-v{version}",
                    ranking,
                )
    else:
        # Judge-only inputs are opened after all product predictions in this cohort exist.
        cohort = (
            campaign["memory"]
            if campaign
            else split.get("memory_live", split["memory_holdout"][:2])
        )
        for i in cohort:
            if not (target / ("memory-" + i + ".json")).is_file():
                raise ValueError("Complete the product run before judging")
        labels = load(a.out / "judge/memory.json")
        for i in [a.case_id] if campaign else cohort:

            def judge():
                row = load(target / ("memory-" + i + ".json"))
                if row.get("error"):
                    return dict(status="product_error", correct=False)
                q = load(a.out / "inputs/memory" / (i + ".json"))
                from reproproof.planner import ModelCallError

                _, caller = live_client(
                    "deepseek", max_tokens=1000, thinking=False, temperature=0
                )

                def grade(messages, allowed):
                    for attempt_number in (1, 2):
                        try:
                            value = caller(messages)
                        except ModelCallError:
                            if attempt_number == 2:
                                raise
                            continue
                        label = (
                            str(value.get("label", "")).strip().casefold()
                            if isinstance(value, dict)
                            else ""
                        )
                        if label in allowed:
                            return {**value, "label": label}
                    raise ValueError("Judge returned an invalid final label")

                verdict = grade(
                    [
                        {
                            "role": "system",
                            "content": 'Evaluate the final position of the reply against the reference and question. Equivalent answers can be correct. Missing a required value, contradictory final position, or abstention on an answerable question is not correct. Return {label:"correct|incorrect|partial|contradictory",reason:string}.',
                        },
                        {
                            "role": "user",
                            "content": json.dumps(
                                dict(
                                    question=q["question"],
                                    reference=labels[i]["answer"],
                                    reply=row["reply"],
                                ),
                                ensure_ascii=False,
                            ),
                        },
                    ],
                    {"correct", "incorrect", "partial", "contradictory"},
                )
                official = None
                if campaign:
                    rubric = upstream_rubric(a.source)
                    gold = labels[i]
                    prompt = rubric(
                        gold["question_type"],
                        q["question"],
                        gold["answer"],
                        row["reply"],
                        abstention=gold["absent"],
                    )
                    official = grade(
                        [
                            {
                                "role": "system",
                                "content": "Apply the following rubric and return JSON {label: yes or no}.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                        {"yes", "no"},
                    )
                return dict(
                    upstream_rubric=official,
                    protocol="same-model final-position diagnostic",
                    verdict=verdict,
                    correct=verdict.get("label") == "correct",
                )

            attempt("judge-" + i, judge)
    if not a.case_id:
        save(target / ("usage-" + a.suite + ".json"), budget.summary())


if __name__ == "__main__":
    main()
