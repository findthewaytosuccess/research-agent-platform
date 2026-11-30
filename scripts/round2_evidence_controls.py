"""Independent diagnostics on public saved requests and intact paper citations."""

import hashlib
import json
import time


def evidence_controls(run, source, root):
    from reproproof.analyst.model import Meter
    from reproproof.harness import actions, loop, reading
    from reproproof.harness.literature import next_evidence_action
    from reproproof.literature_answer import decision
    from reproproof.paper_qa import checked_label, resolve
    from reproproof.research_question import scientific, task
    from reproproof.source_spans import locate

    output = root / "control-results"
    output.mkdir(exist_ok=True)
    read = run.load
    save = run.save

    def measured(key, fn):
        target = output / (key + ".json")
        if target.is_file():
            return read(target)
        token = run.OWNER.set(key)
        group = run.GROUP.set("controls")
        try:
            try:
                data = fn()
            except (ValueError, KeyError, TypeError, OSError) as exc:
                data = {"error": type(exc).__name__, "reason": str(exc)[:300]}
            save(target, data)
            return data
        finally:
            run.GROUP.reset(group)
            run.OWNER.reset(token)

    entries = {
        k: dict(input_schema=v[1])
        for k, v in loop.CORE.items()
        if k != "research.search"
    }
    original = read(source / "issues-complete.json")
    badplans = []
    for case in next(i for i in original if i["id"] == "R2-01")["cases"]:
        key = case["id"]
        parent = source / "qasper" / ("workspace-" + key)
        doc = read(next(parent.glob("deep-research/*/rev-*/corpus.json")))
        invalid = []
        ids = {p["id"] for p in doc}
        for path in sorted(
            (source / "requests" / ("qasper-" + key)).glob("*.response.json")
        ):
            response = read(path)
            if not isinstance(response, dict) or "action" not in response:
                continue
            try:
                actions.normalize(response, entries, ids)
            except actions.ContractError as exc:
                invalid.append(dict(response=path.name, error=exc.detail))
        plan, bound = next_evidence_action(
            "Verify a fact in the supplied paper.",
            doc,
            {},
            [],
            False,
            4,
            set(),
            set(),
            finite=True,
        )
        actual = actions.normalize(
            {"kind": "tool_call", "tool_id": plan.get("id"), "arguments": bound},
            entries,
            ids,
        )
        badplans.append(
            dict(
                id=key,
                invalid=invalid,
                fallback_tool=actual["id"],
                bound_to_current_source=set(actual["arguments"]["focus"]) <= ids,
            )
        )
    frozen = read(source / "diagnostics/offline-counterfactual.json")
    inputs = {
        f: {q["id"]: q for q in read(source / "datasets" / (f + "-inputs.json"))}
        for f in ("pubmedqa", "claim")
    }

    def check(row):
        q = inputs[row["family"]][row["id"]]["question"]
        opt = row["options"]
        raw = q + "\n" + "\n".join(f"({k}) {v}" for k, v in opt.items())
        ref = row["quote"]
        doc = dict(
            id="frozen-excerpt",
            text=ref,
            title="Recorded excerpt",
            public=True,
            access_level="abstract",
        )
        m = Meter(
            "deepseek", dict(model_calls=3, total_tokens=14000, wall_time_seconds=105)
        )
        verdict = resolve(task(raw), [doc], finite=False, call=m.call)
        admitted = [
            k
            for k in opt
            if checked_label(
                verdict,
                k,
                raw,
                opt,
                {"frozen-excerpt": hashlib.sha256(ref.encode()).hexdigest()},
            )
        ]
        without = [
            k
            for k in opt
            if decision(
                opt,
                dict(stance="answered", choice=k, source="s", quote=ref),
                {"s": ref},
            )["stance"]
            == "answered"
        ]
        return dict(
            id=row["id"],
            family=row["family"],
            letters=len(opt),
            verified=admitted,
            without_semantic_review=without,
            verdict=verdict,
            usage=m.summary(),
        )

    from concurrent.futures import ThreadPoolExecutor

    cases = frozen["counterfactual_cases"]
    with ThreadPoolExecutor(max_workers=3) as ex:
        variants = list(
            ex.map(
                lambda row: measured(
                    "cf-" + row["family"] + "-" + row["id"], lambda: check(row)
                ),
                cases,
            )
        )
    instruction = next(
        v
        for v in reading.read.__code__.co_consts
        if isinstance(v, str) and "Internal extraction stage." in v
    )
    formats = []
    for item in read(source / "diagnostics/json-replays/outputs.json"):

        def replay():
            path = (
                source
                / "requests"
                / item["owner"]
                / (item["source_request_id"] + ".request.json")
            )
            old = read(path)
            ctx = json.loads(old["messages"][-1]["content"])
            for k in ("goal", "focus"):
                ctx[k] = scientific(ctx[k])
            ctx["scientific_question"] = ctx["goal"]
            m = Meter(
                "deepseek",
                dict(model_calls=2, total_tokens=24000, wall_time_seconds=110),
            )
            res = m.call(
                "literature.locate_evidence",
                instruction,
                ctx,
                old["options"].get("max_tokens", 900),
            )
            return dict(
                id=item["source_request_id"],
                schema_valid=isinstance(res, dict)
                and isinstance(res.get("facts"), list),
                facts=len(res["facts"]),
                front_format_in_goal="Final answer:" in ctx["goal"],
                usage=m.summary(),
            )

        formats.append(measured("format-" + item["source_request_id"], replay))
    unicode = frozen["unicode_control"]
    data = inputs["pubmedqa"][unicode["id"]]["papers"][0]["text"]
    qs = [v["quote"] for v in unicode["variants"].values()]
    spans = [locate(data, q) for q in qs]
    negative = read(source / "litqa/22306bd7-7e84-415d-aebb-11c6312eb081.json")
    recorded = [
        f.get("quote", "")
        for p in negative.get("papers", [])
        for f in (p.get("facts") or {}).values()
    ]
    save(
        output / "summary.json",
        dict(
            kind="saved tool and whitespace diagnostics; real bounded semantic and JSON requests",
            action_replays=badplans,
            counterfactual=variants,
            formats=formats,
            unicode=dict(
                original_id=unicode["id"],
                offsets=spans,
                same_span=bool(spans[0] and all(v == spans[0] for v in spans)),
                tampered_match=locate(data, qs[0].replace("0.933", "0.934")),
            ),
            truncated_source_diagnostic=dict(
                original_case="22306bd7",
                recorded_ending_mid_word=any(
                    q.rstrip().endswith("were d") for q in recorded
                ),
                control="See the paired complete and truncated inert-component regression",
            ),
        ),
    )


def saved_failures(run, source, root):
    """Inject parser failures at the read boundary on the two original public cases."""
    from reproproof.analyst.service import start_research
    from reproproof.analyst.model import Meter
    from reproproof.library import LiteratureLibrary
    from reproproof.planner import ModelCallError
    from reproproof.paper_qa import resolve
    from reproproof.research_question import task
    import tempfile
    from pathlib import Path

    items = {x["id"]: x for x in run.load(source / "datasets/pubmedqa-inputs.json")}
    rows = []
    for key in ("11411430", "19103915"):
        item = items[key]
        for persistent in (False, True):
            with tempfile.TemporaryDirectory() as work:
                p = Path(work)
                with LiteratureLibrary(p / "library.sqlite") as lib:
                    ids = lib.ingest(item["papers"])["paper_ids"]
                m = Meter(
                    "deepseek", dict(model_calls=8, papers_to_read=4, search_requests=0)
                )
                attempts = []

                def client(role, *args):
                    if role.endswith("locate_evidence"):
                        attempts.append(role)
                        if persistent or len(attempts) == 1:
                            raise ModelCallError(
                                "Injected original parse failure", "invalid_json"
                            )
                        return {"facts": []}
                    if role == "verify_conclusion":
                        return dict(
                            stance="partial",
                            choice=None,
                            relation="",
                            answer="",
                            scope_match=False,
                            conflict=False,
                            evidence_kind="gap",
                            gap="Control tests recovery, not scientific answers.",
                            citations=[],
                        )
                    raise ValueError("Unexpected control action")

                m.call = m._once = client
                state = start_research(
                    dict(
                        question=item["question"] + "\n" + "\n".join(item["choices"]),
                        mode="harness",
                        corpus_mode="provided",
                        model_profile="deepseek",
                        materials=["library:" + k for k in ids],
                        budget=m.limit,
                    ),
                    p,
                    meter=m,
                )
                rec = state["harness"]["actions"]
                rows.append(
                    dict(
                        id=key,
                        control="persistent" if persistent else "transient",
                        attempts=len(attempts),
                        statuses=[v["status"] for v in rec],
                        same_arguments=len(rec) >= 2
                        and rec[0]["arguments"] == rec[1]["arguments"],
                        failure=state["decision"].get("failure"),
                        source_scope=state["effective_source_scope"],
                    )
                )
    orig = next((source / "litqa").glob("22306bd7-*.json"))
    case = run.load(orig)
    corpus = run.load(
        source
        / "litqa"
        / ("workspace-" + case["id"])
        / "deep-research"
        / case["session_id"]
        / case["revision"]
        / "corpus.json"
    )
    by = {p["id"]: p for p in corpus}
    truncated = []
    for p in case["papers"]:
        for fact in (p.get("facts") or {}).values():
            quote = fact["quote"]
            if not quote.rstrip().endswith("were d"):
                continue
            actual = by[p["id"]]["text"]
            start = fact["start"]
            end = fact["end"]
            src = actual[max(0, start - 20) : min(len(actual), end + 90)]

            def choose(role, instruction, ctx, maximum):
                return dict(
                    stance="answered",
                    choice="A",
                    answer="first",
                    relation="supports",
                    conflict=False,
                    scope_match=True,
                    evidence_kind="explicit_absence",
                    conditions="Fixed control",
                    gap="",
                    citations=[{"id": ctx["windows"][0]["id"], "quote": quote}],
                )

            check = resolve(
                task("Which item was NOT detected?\n(A) First\n(B) Second"),
                [
                    dict(
                        id="saved",
                        title="Archived span boundary",
                        access_level="fulltext",
                        text=src,
                    )
                ],
                finite=True,
                call=choose,
            )
            truncated.append(
                dict(
                    start=start,
                    end=end,
                    verified_original=actual[start:end] == quote,
                    next_character_alphabetic=end < len(actual)
                    and actual[end].isalpha(),
                    accepted=check["evidence_checks"]["label_supported"],
                )
            )
    other = next((source / "litqa").glob("20980744-*.json"))
    result = run.load(other)
    ref = run.load(source / "datasets/litqa-judge.json")[result["id"]]
    seen = run.load(
        source
        / "litqa"
        / ("workspace-" + result["id"])
        / "deep-research"
        / result["session_id"]
        / result["revision"]
        / "corpus.json"
    )
    run.save(
        root / "control-results" / "recovery-and-scope.json",
        dict(
            read_faults=rows,
            truncated_saved_span=truncated,
            scope_diagnostic=dict(
                id=result["id"],
                read_sources=[
                    {k: p.get(k) for k in ("id", "doi", "version", "url")}
                    for p in seen
                    if p["id"] in {x["id"] for x in result["papers"]}
                ],
                reference_sources_after_inference=ref.get("sources", []),
                live_reacquisition=False,
            ),
        ),
    )


def rank_controls(run, source, root):
    from reproproof.analyst.retrieval import BM25, candidate_pool, metrics, rerank
    from reproproof.analyst.model import Meter
    from scripts.evaluate_benchmark_repairs import paired

    corpus = run.load(root / "datasets/scifact-corpus.json")
    queries = run.load(root / "datasets/scifact-inputs.json")
    ranks = {r["id"]: r for r in run.load(root / "scifact/rankings.json")}
    index = BM25(corpus)
    folder = root / "rank-controls"
    folder.mkdir(exist_ok=True)
    for q in queries:
        key = q["id"]
        dest = folder / (key + ".json")
        if dest.exists():
            continue
        row = ranks[key]
        extensions = row.get("expansions", [])
        fixed = row.get("V1", [])
        first, snips = index.rank(q["question"], 200)
        result = dict(
            id=key,
            original=first,
            fixed=fixed,
            model=row.get("V2", []),
            original_error=row.get("error"),
            base_cost={k: row.get(k) for k in ("tokens", "seconds", "model_calls")},
            seed_query=q["question"],
            expansions=extensions,
            channels={},
            arms={},
        )
        for channel in ("baseline", "entity", "latent"):
            started = time.monotonic()
            ids, _ = candidate_pool(
                index, q["question"], extensions, depth=200, channel=channel
            )
            result["channels"][channel] = dict(
                ids=ids, seconds=time.monotonic() - started
            )
        if fixed:

            def trial(args):
                count, chars = args
                m = Meter(
                    "deepseek",
                    dict(model_calls=3, total_tokens=54000, wall_time_seconds=120),
                )
                audit = {}
                owner = run.OWNER.set("rank-control-" + key + f"-{count}-{chars}")
                group = run.GROUP.set("ranking-control")
                try:
                    actual, _ = rerank(
                        fixed,
                        index.docs,
                        snips,
                        q["question"],
                        first,
                        m,
                        version=2,
                        visible_limit=count,
                        snippet_chars=chars,
                        audit=audit,
                    )
                    return dict(order=actual, check=audit, usage=m.summary())
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    return dict(error=str(exc)[:220], order=[], usage=m.summary())
                finally:
                    run.GROUP.reset(group)
                    run.OWNER.reset(owner)

            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=2) as ex:
                result["arms"].update(
                    zip(
                        ("visible16", "snippet320"),
                        ex.map(trial, ((16, 520), (32, 320))),
                    )
                )
            prev = row.get("V2", [])
            result["arms"]["fused"] = dict(
                order=sorted(
                    fixed,
                    key=lambda d: -(
                        1 / (30 + fixed.index(d)) + 1 / (30 + prev.index(d))
                    ),
                )
                if set(prev) == set(fixed)
                else []
            )
        run.save(dest, result)
    # Independent scoring begins only after every blind prediction was written.
    labels = run.load(root / "datasets/scifact-judge.json")
    scores = []
    for q in queries:
        key = q["id"]
        row = run.load(folder / (key + ".json"))
        gold = labels[key]

        def measure(ids):
            return dict(
                **metrics(ids, gold),
                **{
                    f"recall{k}": len(set(ids[:k]) & set(gold)) / len(gold)
                    for k in (50, 100, 200)
                },
            )

        scores.append(
            dict(
                id=key,
                methods={k: measure(v["ids"]) for k, v in row["channels"].items()},
                stages={
                    name: len(set(ids) & set(gold))
                    for name, ids in (
                        ("V0@50", row["original"][:50]),
                        ("V1@50", row["fixed"]),
                        ("visible", row["fixed"][:32]),
                        ("final@10", row["model"][:10]),
                    )
                },
                ranking={
                    "model": measure(row["model"]),
                    **{k: measure(v["order"]) for k, v in row["arms"].items()},
                },
            )
        )
    import statistics

    aggregate = {
        k: {
            metric: statistics.mean(r["methods"][k][metric] for r in scores)
            for metric in ("recall50", "recall100", "recall200", "ndcg10")
        }
        for k in ("baseline", "entity", "latent")
    }
    comparisons = {
        k: paired(
            [
                r["ranking"].get(k, {"ndcg10": 0})["ndcg10"]
                - r["ranking"]["model"]["ndcg10"]
                for r in scores
            ]
        )
        for k in ("fused", "visible16", "snippet320")
    }
    run.save(
        folder / "scored.json",
        dict(
            n=len(scores),
            candidate_arms=aggregate,
            paired_reranking=comparisons,
            rows=scores,
            default_changed=False,
        ),
    )
