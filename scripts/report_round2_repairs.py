"""Assemble R2 case-level outcomes from immutable predictions and independently saved scores."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import json
from pathlib import Path
import sqlite3
import statistics

from replay_round2_repairs import read, write, module, digest, PIN

FAMILIES = ("qasper", "pubmedqa", "claim", "memory", "litqa", "scifact")


def qasper_values(folder, rows):
    keys = read(folder / "datasets/qasper-judge.json")
    pred = read(folder / "qasper/predictions.json")
    official = folder / "sources/qasper-evaluator.py"
    if digest(official) != PIN["sources/qasper-evaluator.py"]:
        raise ValueError("Unrecognized QASPER scorer")
    scorer = module("r2_qasper_stats", official)
    gold = {k: info["references"] for k, info in keys.items()}
    empty = {k: dict(answer=pred[k]["answer"], evidence=[]) for k in gold}
    positive = {k: g for k, g in gold.items() if keys[k]["sampling_type"] != "none"}
    # Sensitivity, retaining every failed/missing answer: allow only the published structured answer or a presentation prefix.
    import re

    raw = {r["id"]: r for r in read(folder / "qasper/outputs.json")}
    tolerant = {}
    for k in gold:
        r = raw[k]
        t = r.get("product_answer", "")
        lines = re.findall(
            r"(?im)^\s*(?:final\s+answer|最终答案)\s*[:：]\s*(.+?)\s*$", t
        )
        ans = (
            lines[-1]
            if lines
            else ((r.get("decision") or {}).get("answer") or {}).get("text") or t
        )
        tolerant[k] = {**pred[k], "answer": ans}
    return dict(
        empty_evidence_f1=scorer.evaluate(gold, empty)["Evidence F1"],
        answerable_evidence_f1=scorer.evaluate(
            positive, {k: pred[k] for k in positive}
        )["Evidence F1"]
        if positive
        else None,
        tolerant_answer_f1=scorer.evaluate(gold, tolerant)["Answer F1"],
        answerable_count=len(positive),
    )


def collect(folder, family):
    base = folder / family
    s = read(base / "scored.json")
    if family == "scifact":
        raw = {r["id"]: r for r in read(base / "rankings.json")}
        rows = []
        for row in s["rows"]:
            k = row["query_id"]
            r = raw[k]
            rows.append(
                {
                    **row,
                    "receipt": str(base / (k + ".json")),
                    "status": "failed" if r.get("error") else "returned",
                    "failure": r.get("error"),
                    "charged": r.get("tokens"),
                    "calls": r.get("model_calls"),
                    "ndcg10_v0": row["methods"]["V0"]["ndcg10"],
                    "ndcg10_v1": row["methods"]["V1"]["ndcg10"],
                    "ndcg10_v2": row["methods"]["V2"]["ndcg10"],
                    "recall10_v2": row["methods"]["V2"]["recall10"],
                    "mrr10_v2": row["methods"]["V2"]["mrr10"],
                }
            )
        return dict(
            denominator=s["denominator"], macro=s["macro"], splits=s.get("splits", {})
        ), rows
    records = read(base / "outputs.json")
    raw = {r["id"]: r for r in records}
    scores = s["summary"].copy()
    rows = []
    for row in s["rows"]:
        r = raw[row["id"]]
        de = r.get("decision") or {}
        proof = de.get("evidence_checks") or {}
        use = r.get("usage") or {}
        features = (r.get("receipt") or {}).get("evidence") or {}
        rows.append(
            dict(
                id=row["id"],
                family=family,
                status=r.get("status"),
                goal_status=r.get("goal_status") or features.get("stance"),
                execution_status=de.get("execution_status"),
                failure=de.get("failure") or r.get("error"),
                source_located=proof.get("source_located"),
                label_supported=proof.get("label_supported"),
                complete_text=proof.get("complete_text"),
                read=bool(r.get("papers")),
                evidence_count=len(de.get("citations") or []),
                answer_f1=row.get("answer_f1"),
                evidence_f1=row.get("evidence_f1"),
                correct=row.get("correct"),
                strict_correct=row.get("strict_correct"),
                final_line=row.get("final_answer_line"),
                gold=row.get("gold"),
                prediction=row.get("prediction"),
                answer=(de.get("answer") or {}).get("text"),
                choice=de.get("choice"),
                fields=features.get("field_coverage"),
                calculation=features.get("calculation"),
                charged=use.get("charged_tokens"),
                calls=use.get("model_calls"),
                seconds=r.get("seconds"),
                receipt=str(base / (row["id"] + ".json")),
            )
        )
    scores.update(
        stances=dict(Counter(r["goal_status"] for r in rows)),
        supported=sum(r["label_supported"] is True for r in rows),
        located=sum(r["source_located"] is True for r in rows),
        errors=sum(bool(r["failure"]) for r in rows),
    )
    if family == "qasper":
        scores.update(qasper_values(folder, s["rows"]))
    if family == "memory":
        scores["disagreements"] = [
            r["id"] for r in rows if r["strict_correct"] != r["correct"]
        ]
    if family in ("pubmedqa", "claim"):
        confusion = defaultdict(Counter)
        for r in rows:
            confusion[r["gold"]][r["prediction"]] += 1
        scores["confusion"] = dict(confusion)
    return scores, rows


def costs(dbfile):
    with sqlite3.connect(dbfile.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT family,state,owner,charged,measured,reserve,detail FROM calls"
        )
        groups = defaultdict(
            lambda: dict(
                calls=0, measured=0, accounted=0, upper_bounds=0, inflight=0, failed=0
            )
        )
        models = set()
        for row in rows:
            g = groups[row["family"]]
            g["calls"] += 1
            g["accounted"] += (
                row["reserve"] if row["state"] == "inflight" else row["charged"]
            )
            g["inflight"] += int(row["state"] == "inflight")
            g["failed"] += int(row["state"] == "failed")
            g["measured"] += row["measured"] or 0
            g["upper_bounds"] += int(row["measured"] is None and bool(row["charged"]))
            detail = json.loads(row["detail"])
            model = detail.get("model")
            if model:
                models.add(model)
    return dict(
        groups=dict(groups),
        models=sorted(models),
        **{
            k: sum(g[k] for g in groups.values())
            for k in (
                "calls",
                "measured",
                "accounted",
                "upper_bounds",
                "inflight",
                "failed",
            )
        },
    )


def factorial(base):
    ids = set(read(base / "budget-selection.json")["litqa"])
    rows = []
    for folder, search, tokens in (
        ("release-regression", 5, 28000),
        ("budget-search12", 12, 28000),
        ("budget-tokens56k", 5, 56000),
        ("budget-joint", 12, 56000),
    ):
        path = base / folder / "litqa"
        cases = [r for r in read(path / "scored.json")["rows"] if r["id"] in ids]
        if {r["id"] for r in cases} != ids:
            raise ValueError("Incomplete budget comparison")
        examples = [read(path / (r["id"] + ".json")) for r in cases]
        use = [r["usage"] for r in examples]
        correct = sum(x["correct"] for x in cases)
        charged = sum(u["charged_tokens"] for u in use)
        gain = correct - rows[0]["correct"] if rows else 0
        rows.append(
            dict(
                arm=folder,
                n=len(cases),
                search_limit=search,
                token_limit=tokens,
                correct=correct,
                answered=sum(x["answered"] for x in cases),
                charged=charged,
                seconds=sum(x["seconds"] for x in examples),
                additional_tokens_per_added_correct=(charged - rows[0]["charged"])
                / gain
                if gain > 0
                else None,
                query_rounds=sum(u["query_rounds"] for u in use),
                backend_dispatches=sum(u["discovery_requests"] for u in use),
                wire_requests=sum(u["provider_http_requests"] for u in use),
                fulltext_attempts=sum(u["fulltext_attempts"] for u in use),
            )
        )
    return rows


def backend_counts(folder):
    records = read(folder / "litqa/outputs.json")
    stats = defaultdict(Counter)
    for r in records:
        for event in r.get("usage", {}).get("provider_events") or []:
            s = stats[event["provider"]]
            s[event["status"]] += 1
            s["dispatched"] += event.get("sent", 0)
            s["cache_hits"] += event.get("route") == "cache"
            if event.get("sent") == 0 and event.get("status") not in {
                "ok",
                "no_results",
            }:
                s["deferred"] += 1
        if r.get("report"):
            folder = Path(r["report"]).parent
            if (folder / "papers.json").is_file():
                for p in read(folder / "papers.json").values():
                    facts = p.get("facts") or {}
                    stats[p.get("provider") or "unattributed"][
                        "located_distinct_spans"
                    ] += len(
                        {
                            (v.get("artifact_ref"), v.get("start"), v.get("end"))
                            for v in facts.values()
                        }
                    )
    return stats


def ledger_index(base, out):
    files = {
        p.name.removesuffix(".request.json"): p
        for p in base.glob("*/requests/*/*.request.json")
    }
    with closing(
        sqlite3.connect(
            (base / "usage.sqlite").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        db.row_factory = sqlite3.Row
        with (out / "model-calls.csv").open(
            "w", encoding="utf-8-sig", newline=""
        ) as stream:
            fields = (
                "id",
                "family",
                "owner",
                "state",
                "reserve",
                "measured",
                "charged",
                "basis",
                "model",
                "finish_reason",
                "error",
                "seconds",
                "request",
                "response",
            )
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in db.execute(
                "SELECT id,family,owner,state,reserve,measured,charged,detail FROM calls ORDER BY rowid"
            ):
                v = dict(row)
                detail = json.loads(v.pop("detail"))
                p = files.get(v["id"])
                response = (
                    p.with_name(p.name.replace(".request.json", ".response.json"))
                    if p
                    else None
                )
                writer.writerow(
                    {
                        **v,
                        "basis": detail.get("counted_basis"),
                        "model": detail.get("model"),
                        "finish_reason": detail.get("finish_reason"),
                        "error": detail.get("adapter_error")
                        or detail.get("error_code"),
                        "seconds": detail.get("elapsed_seconds"),
                        "request": str(p) if p else "",
                        "response": str(response)
                        if response and response.is_file()
                        else "",
                    }
                )


def original_integrity(original):
    checked = {}
    problems = []
    dataset = read(original / "sampling-freeze.json")["input_hashes"]
    checks = {
        "frozen_product": (
            original / "snapshot",
            read(original / "source-before.json")["files"],
        ),
        "benchmark_inputs": (
            original / "datasets",
            [{"path": name, **values} for name, values in dataset.items()],
        ),
    }
    for name, (root, items) in checks.items():
        checked[name] = 0
        for entry in items:
            p = (root / entry["path"]).resolve()
            if (
                not p.is_relative_to(root.resolve())
                or not p.is_file()
                or digest(p) != entry["sha256"]
            ):
                problems.append(entry["path"])
                continue
            checked[name] += 1
    return dict(checked=checked, mismatches=problems)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--original", type=Path, required=True)
    p.add_argument("--validation", type=Path)
    args = p.parse_args()
    base = args.root.resolve()
    orig = args.original.resolve()
    out = base / "delivery"
    out.mkdir(exist_ok=True)
    prereg = read(orig / "sampling-freeze.json")["cohorts"]
    all_rows = []
    mainstats = {}
    unrun = {}
    for f in FAMILIES:
        folder = base / (
            "release-final"
            if f in {"pubmedqa", "claim", "qasper", "memory"}
            else "release-regression"
        )
        metrics, rows = collect(folder, f)
        mainstats[f] = metrics
        for row in rows:
            all_rows.append(
                {
                    **row,
                    "id": row.get("id", row.get("query_id")),
                    "phase": "regression",
                    "family": f,
                }
            )
        done = {r.get("id", r.get("query_id")) for r in rows}
        unrun[f] = sorted(set(prereg[f]["paired"] + prereg[f]["new"]) - done)
        all_rows.extend(
            dict(
                phase="regression",
                family=f,
                id=k,
                status="not_run",
                reason="outside the prespecified live topic selection",
            )
            for k in unrun[f]
        )
    confirmations = {}
    for folder, groups in (
        ("confirmed", FAMILIES),
        ("closed-final", ("qasper", "pubmedqa", "claim")),
        ("memory-independent", ("memory",)),
        ("memory-fresh-final", ("memory",)),
    ):
        confirmations[folder] = {}
        for f in groups:
            metric, rows = collect(base / folder, f)
            confirmations[folder][f] = metric
            for r in rows:
                all_rows.append(
                    {
                        **r,
                        "id": r.get("id", r.get("query_id")),
                        "family": f,
                        "phase": folder,
                    }
                )
    ir = {
        group: read(base / group / "rank-controls/scored.json")
        for group in ("release-regression", "confirmed")
    }
    diag = read(base / "release-regression/control-results/summary.json")
    history = read(orig / "summary-final.json")
    bank = costs(base / "usage.sqlite")
    http = read(base / "release-final/http-acceptance/receipt.json")
    valid = read(args.validation) if args.validation else None
    if sum(r["phase"] == "regression" for r in all_rows) != 120:
        raise ValueError("Frozen 120-case denominator changed")
    for f in FAMILIES:
        actual = [
            r["id"] for r in all_rows if r["phase"] == "regression" and r["family"] == f
        ]
        if len(actual) != len(set(actual)) or set(actual) != set(
            prereg[f]["new"] + prereg[f]["paired"]
        ):
            raise ValueError("Case membership drift in " + f)

    def paired_metric(f, key):
        before = read(orig / f / "scored.json")["rows"]
        if f == "scifact":
            old = {r["query_id"]: r["methods"]["V2"]["ndcg10"] for r in before}
        else:
            old = {r["id"]: r[key] for r in before}
        both = [
            r
            for r in all_rows
            if r["phase"] == "regression"
            and r["family"] == f
            and r["status"] != "not_run"
        ]
        from evaluate_benchmark_repairs import paired

        base_values = [float(old[r["id"]]) for r in both]
        after = [float(r[key]) for r in both]
        return dict(
            n=len(both),
            before=statistics.mean(base_values),
            after=statistics.mean(after),
            paired=paired([b - a for a, b in zip(base_values, after)]),
        )

    comparisons = {
        f: paired_metric(
            f,
            "ndcg10_v2"
            if f == "scifact"
            else "answer_f1"
            if f == "qasper"
            else "correct",
        )
        for f in FAMILIES
    }
    report = dict(
        baseline=history,
        regression=mainstats,
        confirmation=confirmations,
        not_run=unrun,
        diagnostics=diag,
        ranking=ir,
        budget_factorial=factorial(base),
        backend={
            k: backend_counts(base / k)
            for k in (
                "release-regression",
                "confirmed",
                "budget-search12",
                "budget-tokens56k",
                "budget-joint",
            )
        },
        usage=bank,
        http=http,
        clean_validation=dict(file=str(args.validation), passed=valid["passed"])
        if valid
        else None,
    )
    report.update(
        same_id_comparison=comparisons,
        integrity=original_integrity(orig),
        saved_failures=read(
            base / "release-regression/control-results/recovery-and-scope.json"
        ),
        duplicate_import_replay=read(base / "import-diagnostic/memory/scored.json")[
            "summary"
        ],
        original_distribution={
            f: {k: len(v) for k, v in cohorts.items() if k in ("paired", "new")}
            for f, cohorts in prereg.items()
        },
    )
    if valid:
        import re

        count_log = (args.validation.parent / "tests.stderr.log").read_text(
            encoding="utf-8", errors="replace"
        )
        n = int(re.search(r"Ran (\d+) tests?", count_log)[1])
        m = re.search(r"OK \(skipped=(\d+)\)", count_log)
        skip = int(m[1]) if m else 0
        report["clean_validation"].update(
            tests=n,
            skipped=skip,
            passed_tests=n - skip if valid["passed"] else None,
            commands={k: r["exit_code"] for k, r in valid["commands"].items()},
            verified_bundles=len(valid["old_bundle_replays"]),
        )
    artifacts = {
        "locked_replay": "citation-replay",
        "first_live": "citation-live-pair",
        "final_live": "scalar-live-pair",
        "saved_scalars": "saved-scalar-checks",
        "native_replay": "frozen-verdict-checks",
    }
    report["citation_followup"] = {
        tag: read(out / (file + ".json"))
        for tag, file in artifacts.items()
        if (out / (file + ".json")).is_file()
    }
    direct = base / "numeric-diagnostic"
    if (direct / "qasper/scored.json").is_file():
        frozen = read(direct / "sampling-freeze.json")["cases"]
        diagnostics = []
        for row in read(direct / "qasper/outputs.json"):
            key = row["id"]
            previous = read(base / frozen[key]["previous"] / "qasper" / (key + ".json"))
            decision = row.get("decision") or {}
            diagnostics.append(
                dict(
                    id=key,
                    reason=frozen[key]["reason"],
                    prior_stance=(previous.get("decision") or {}).get("stance"),
                    prior_answer=(
                        (previous.get("decision") or {}).get("answer") or {}
                    ).get("text"),
                    stance=decision.get("stance"),
                    answer=(decision.get("answer") or {}).get("text"),
                    failure=decision.get("failure"),
                    gap=decision.get("gap"),
                    checks=decision.get("evidence_checks"),
                    tool_failures=[
                        v
                        for v in (row.get("harness") or {}).get("actions", [])
                        if v.get("status") == "failed"
                    ],
                    model_usage=row["usage"],
                    report=row["report"],
                )
            )
        report["numeric_diagnostic"] = dict(
            kind="exposed public failures rerun using the final product, not a blind sample",
            solver_commit=read(direct / "implementation-qasper.json")["commit"],
            rows=diagnostics,
            scores=read(direct / "qasper/scored.json")["summary"],
        )
        write(out / "numeric-diagnostic.json", report["numeric_diagnostic"])
    write(out / "acceptance.json", report)
    write(out / "per-case.json", all_rows)
    ledger_index(base, out)
    from round2_issue_report import write_delivery

    write_delivery(out, report, all_rows, orig, base)
    csv_cols = (
        "phase",
        "family",
        "id",
        "status",
        "execution_status",
        "goal_status",
        "correct",
        "strict_correct",
        "answer_f1",
        "evidence_f1",
        "gold",
        "prediction",
        "ndcg10_v0",
        "ndcg10_v1",
        "ndcg10_v2",
        "recall10_v2",
        "mrr10_v2",
        "label_supported",
        "source_located",
        "calls",
        "charged",
        "seconds",
        "reason",
        "receipt",
    )
    with (out / "per-case.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        wr = csv.DictWriter(stream, fieldnames=csv_cols, extrasaction="ignore")
        wr.writeheader()
        wr.writerows(all_rows)
    print(
        "Accounted calls / tokens / pending:",
        bank["calls"],
        bank["accounted"],
        bank["inflight"],
    )
    print(
        "Original cases:",
        120,
        "live:",
        120 - sum(map(len, unrun.values())),
        "HTTP:",
        http["passed"],
        "clean:",
        valid and valid["passed"],
    )
    return int(
        bool(bank["inflight"])
        or bool(report["integrity"]["mismatches"])
        or not http["passed"]
        or (valid is not None and not valid["passed"])
    )


if __name__ == "__main__":
    raise SystemExit(main())
