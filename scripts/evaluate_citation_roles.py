"""Score identical saved verdicts before/after citation attribution, and a separate blind live pair."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys

from evaluate_benchmark_repairs import paired
from replay_round2_repairs import PROJECT, PIN, digest, read, stage, write

sys.path.insert(0, str(PROJECT))
from reproproof.paper_qa import answer_reports_gap, citation_view, resolve  # noqa: E402
from reproproof.research_question import task  # noqa: E402
from reproproof.paper_quantities import scalar_check  # noqa: E402


def score_projection(source, runroot, group):
    previous = runroot / group
    recorded = read(previous / "qasper/outputs.json")
    dest = runroot / "citation-projection" / group
    fresh = not dest.exists()
    if fresh:
        stage(
            source,
            dest,
            {
                family: []
                for family in (
                    "qasper",
                    "pubmedqa",
                    "claim",
                    "memory",
                    "scifact",
                    "litqa",
                )
            },
        )
    original_predictions = []
    for row in recorded:
        folded = dict(row)
        decision = row.get("decision")
        if decision and decision.get("stance") == "unanswerable":
            revision = Path(row["report"]).resolve().parent
            if not revision.is_relative_to(previous.resolve()):
                raise ValueError("Frozen report is outside its registered run")
            corpus = read(revision / "corpus.json")
            spec = task(read(revision / "request.json")["question"])
            folded["decision"] = citation_view(spec, decision, corpus)
            folded["product_answer"] = folded["decision"]["text"]
            if folded["decision"]["stance"] != decision["stance"]:
                raise ValueError("Citation-only projection changed the stance")
        original_predictions.append(folded)
    if fresh:
        write(dest / "qasper/outputs.json", original_predictions)
    elif read(dest / "qasper/outputs.json") != original_predictions:
        raise ValueError(
            "Saved projection no longer matches these predictions; use an independent output root"
        )
    # Inference above only sees the registered decision, request and source snapshot.
    # The next process uses the pinned official scorer on the same solver inputs and references.
    for suffix in ("inputs", "judge"):
        name = f"qasper-{suffix}.json"
        if fresh:
            shutil.copyfile(previous / "datasets" / name, dest / "datasets" / name)
        elif digest(previous / "datasets" / name) != digest(dest / "datasets" / name):
            raise ValueError(
                "Saved projection inputs differ from the pinned reference files"
            )
    if (
        digest(dest / "sources/qasper-evaluator.py")
        != PIN["sources/qasper-evaluator.py"]
    ):
        raise ValueError("Unexpected scorer version")
    if not fresh and (dest / "qasper/scored.json").is_file():
        return summarize(
            previous, dest, recorded, original_predictions, render_only=True
        )
    subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(PROJECT / "scripts/replay_round2_repairs.py"),
            "score",
            "--source",
            str(source),
            "--out",
            str(dest),
            "--ledger",
            str(runroot / "usage.sqlite"),
            "--token-ceiling",
            "4000000",
            "--family",
            "qasper",
        ],
        check=True,
        capture_output=True,
    )
    return summarize(previous, dest, recorded, original_predictions, render_only=True)


def summarize(before, after, old_rows, new_rows, *, render_only):
    one = read(before / "qasper/scored.json")
    two = read(after / "qasper/scored.json")
    before_labels = {v["id"]: v for v in one["rows"]}
    old = {v["id"]: v for v in old_rows}
    new = {v["id"]: v for v in new_rows}
    if (
        set(before_labels) != set(old)
        or set(old) != set(new)
        or set(old) != {v["id"] for v in two["rows"]}
    ):
        raise ValueError("The two arms contain different cases")
    if digest(before / "datasets/qasper-inputs.json") != digest(
        after / "datasets/qasper-inputs.json"
    ) or digest(before / "datasets/qasper-judge.json") != digest(
        after / "datasets/qasper-judge.json"
    ):
        raise ValueError("Paired inputs or references have changed")
    from report_round2_repairs import qasper_values

    rows = []
    for final in two["rows"]:
        key = final["id"]
        base = before_labels[key]
        initial = old[key].get("decision") or {}
        current = new[key].get("decision") or {}
        context = current.get("review_context") or []

        def pointers(spans):
            return {
                (s["source"], s["sha256"], s["start"], s["end"], s.get("evidence_id"))
                for s in spans
            }

        same_refs = pointers(initial.get("citations", [])) == pointers(
            [*current.get("citations", []), *context]
        )
        if render_only and (not same_refs or base["answer"] != final["answer"]):
            raise ValueError(
                f"Source provenance or the scored answer changed during rendering for {key}"
            )
        rows.append(
            dict(
                id=key,
                kind=final["type"],
                answer_before=base["answer"],
                answer_after=final["answer"],
                answer_f1_before=base["answer_f1"],
                answer_f1_after=final["answer_f1"],
                evidence_before=base["evidence_f1"],
                evidence_after=final["evidence_f1"],
                background_spans=len(context),
                supporting_citations=len(current.get("citations") or []),
                same_refs=same_refs,
                stance=current.get("stance"),
                scalar_check=(current.get("evidence_checks") or {}).get(
                    "numeric_support"
                ),
                scalar_followup=(current.get("evidence_checks") or {}).get(
                    "numeric_followup"
                ),
                before_report=old[key].get("report"),
                after_report=new[key].get("report"),
            )
        )
    return dict(
        n=len(rows),
        render_only=render_only,
        input_sha256=digest(before / "datasets/qasper-inputs.json"),
        scorer_sha256=two["scorer_sha256"],
        before={**one["summary"], **qasper_values(before, one["rows"])},
        after={**two["summary"], **qasper_values(after, two["rows"])},
        rows=rows,
        paired_answer=paired(
            [r["answer_f1_after"] - r["answer_f1_before"] for r in rows]
        ),
        paired_evidence=paired(
            [r["evidence_after"] - r["evidence_before"] for r in rows]
        ),
        background_spans=sum(r["background_spans"] for r in rows),
        unchanged_answers=sum(r["answer_before"] == r["answer_after"] for r in rows),
    )


def audit_saved_scalars(folder):
    """Inspect the first live candidate's circulated answers against its intact quoted spans."""
    questions = {
        row["id"]: row["question"]
        for row in read(folder / "datasets/qasper-inputs.json")
    }
    checks = []
    for row in read(folder / "qasper/outputs.json"):
        decision = row.get("decision") or {}
        if decision.get("stance") != "answered":
            continue
        citations = decision.get("citations") or []
        answer = (decision.get("answer") or {}).get("text", "")
        check = scalar_check(questions[row["id"]], answer, citations)
        if check:
            checks.append(
                dict(
                    id=row["id"],
                    question=questions[row["id"]],
                    answer=answer,
                    check=check,
                    original_report=row["report"],
                    citations=citations,
                )
            )
    return dict(
        phase="saved_product_verdicts", calls=0, examined=len(questions), scalars=checks
    )


def replay_numeric_responses(root):
    """Inject only the actual first verifier response. No fresh follow-up is fabricated."""
    cases = read(root / "numeric-diagnostic/sampling-freeze.json")["cases"]
    traces = []
    for key, source in cases.items():
        folder = root / source["previous"]
        row = read(folder / "qasper" / (key + ".json"))
        revision = Path(row["report"]).resolve().parent
        if not revision.is_relative_to(folder.resolve()):
            raise ValueError("Diagnostic source outside its registered workspace")
        papers = read(revision / "corpus.json")
        spec = task(read(revision / "request.json")["question"])
        events = []
        saved = []
        for path in (folder / "requests" / ("qasper-" + key)).glob("*.request.json"):
            ctx = json.loads(read(path)["messages"][-1]["content"])
            if "windows" in ctx:
                saved.append(
                    (
                        ctx,
                        read(
                            path.with_name(path.name.replace(".request", ".response"))
                        ),
                        path,
                    )
                )
        if len(saved) != 1:
            raise ValueError("A single original verifier response is required")
        ctx, verdict, path = saved[0]
        originals = {w["id"]: w for w in ctx["windows"]}
        for p in papers:
            p["read_spans"] = [
                (w["start"], w["end"])
                for w in originals.values()
                if w["source"] == p["id"]
            ]

        def original_reader(role, instruction, payload, maximum):
            events.append(role)
            if role != "verify_conclusion":
                raise OSError("No saved response to this follow-up")
            current = {w["id"]: w for w in payload["windows"]}
            if payload["complete_text"] and not ctx["complete_text"]:
                raise ValueError(
                    "A recorded partial reading cannot certify complete coverage"
                )
            if any(
                current.get(ref["id"]) != originals.get(ref["id"])
                or ref["id"] not in originals
                for ref in verdict["citations"]
            ):
                raise ValueError("Recorded citation is outside these original windows")
            return deepcopy(verdict)

        decision = resolve(
            spec,
            papers,
            finite=ctx["finite_scope"],
            call=original_reader,
            capacity=27000,
        )
        traces.append(
            dict(
                id=key,
                reason=source["reason"],
                prior_stance=row["decision"]["stance"],
                prior_answer=verdict["answer"],
                original_request=str(path),
                request_sha256=digest(path),
                events=events,
                decision=decision,
            )
        )
    return dict(
        kind="saved first model responses through the current native verifier",
        new_model_calls=0,
        rows=traces,
    )


def replay_budget_denials(folder):
    """Return saved successful reads, then raise the recorded host-side budget error."""
    from tempfile import TemporaryDirectory
    from reproproof.analyst.model import BudgetError, Meter
    from reproproof.analyst.service import start_research
    from reproproof.library import LiteratureLibrary

    inputs = {r["id"]: r for r in read(folder / "datasets/qasper-inputs.json")}
    results = []
    for row in read(folder / "qasper/outputs.json"):
        key = row["id"]
        errors = [str(e) for e in row.get("errors") or []]
        errors += [
            a["reason"]
            for a in (row.get("harness") or {}).get("actions", [])
            if a.get("status") == "failed" and a.get("reason")
        ]
        reason = next((m for m in errors if "before sending request" in m), None)
        if not reason:
            continue
        responses = [
            read(p)
            for p in (folder / "requests" / ("qasper-" + key)).glob("*.response.json")
        ]
        facts = [v for v in responses if isinstance(v, dict) and "facts" in v]
        roles = []

        def adapter(role, *args):
            roles.append(role)
            if role.endswith("locate_evidence") and facts:
                return facts.pop(0)
            raise BudgetError(reason.removeprefix("BudgetError: "))

        with TemporaryDirectory() as work:
            path = Path(work)
            with LiteratureLibrary(path / "library.sqlite") as lib:
                ids = lib.ingest(inputs[key]["papers"])["paper_ids"]
            meter = Meter(
                "deepseek", dict(model_calls=12, papers_to_read=4, search_requests=0)
            )
            meter._once = meter.call = adapter
            req = dict(
                question=inputs[key]["question"],
                model_profile="deepseek",
                mode="harness",
                corpus_mode="provided",
                materials=["library:" + p for p in ids],
                budget=meter.limit,
            )
            state = start_research(req, path, meter=meter)
        failure = state["decision"].get("failure") or {}
        if failure.get("code") != "budget_exhausted":
            raise ValueError("Budget reason was lost at the product boundary")
        results.append(
            dict(
                id=key,
                original_stance=row["decision"]["stance"],
                roles=roles,
                stance=state["decision"]["stance"],
                failure=failure,
            )
        )
    return results


def stage_numeric_diagnostics(source, root):
    """Select exposed failures by saved solver output alone, then seal references for scoring."""
    selected = {}
    keys = {}
    reasons = {}
    for group in ("citation-after", "scalar-after"):
        folder = root / group
        inputs = {v["id"]: v for v in read(folder / "datasets/qasper-inputs.json")}
        for row in read(folder / "qasper/outputs.json"):
            decision = row.get("decision") or {}
            if decision.get("stance") != "answered":
                continue
            item = inputs[row["id"]]
            answer = (decision.get("answer") or {}).get("text", "")
            check = scalar_check(
                item["question"], answer, decision.get("citations") or []
            )
            if check and check["status"] == "unverified":
                reason = "quantity_without_matched_measurement"
            elif check and answer_reports_gap(item["question"], answer):
                reason = "declared_missing_target_with_another_quantity"
            else:
                continue
            selected[item["id"]] = item
            reasons[item["id"]] = dict(previous=group, reason=reason)
        # Reference records are only copied after deciding eligibility from solver outputs.
        for ident, ref in read(folder / "datasets/qasper-judge.json").items():
            if ident in selected:
                keys[ident] = ref
    if not selected or set(keys) != set(selected):
        raise ValueError("Could not bind the diagnostic inputs and scoring references")
    dest = root / "numeric-diagnostic"
    stage(
        source,
        dest,
        {
            name: []
            for name in ("qasper", "pubmedqa", "claim", "memory", "scifact", "litqa")
        },
    )
    write(dest / "datasets/qasper-inputs.json", list(selected.values()))
    write(dest / "datasets/qasper-judge.json", keys)
    write(dest / "selection.json", {"qasper": list(selected)})
    write(
        dest / "sampling-freeze.json",
        dict(
            kind="exposed_failure_diagnostic",
            selected_by="saved answer and citation, no reference answer",
            cases=reasons,
            cohorts={"qasper": {"paired": list(selected), "new": []}},
            input_sha256=digest(dest / "datasets/qasper-inputs.json"),
        ),
    )
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument(
        "--phase",
        choices=(
            "replay",
            "live",
            "final",
            "saved-scalars",
            "stage-diagnostic",
            "replay-numeric",
        ),
        required=True,
    )
    args = parser.parse_args()
    root = args.root.resolve()
    source = args.source.resolve()
    if root.is_relative_to(source):
        parser.error("Use an independent output root")
    if args.phase == "stage-diagnostic":
        print(stage_numeric_diagnostics(source, root))
        return
    if args.phase == "replay":
        outcomes = {}
        for group in ("release-final", "confirmed", "closed-final"):
            outcomes[group] = score_projection(source, root, group)
        target = root / "delivery/citation-replay.json"
    elif args.phase == "replay-numeric":
        outcomes = replay_numeric_responses(root)
        if (root / "numeric-diagnostic/qasper/outputs.json").is_file():
            outcomes["budget_replay"] = replay_budget_denials(
                root / "numeric-diagnostic"
            )
        target = root / "delivery/frozen-verdict-checks.json"
    elif args.phase == "saved-scalars":
        outcomes = audit_saved_scalars(root / "citation-after")
        target = root / "delivery/saved-scalar-checks.json"
    else:
        arm = "scalar" if args.phase == "final" else "citation"
        before = root / (arm + "-before")
        after = root / (arm + "-after")
        outcomes = summarize(
            before,
            after,
            read(before / "qasper/outputs.json"),
            read(after / "qasper/outputs.json"),
            render_only=False,
        )
        outcomes["solver_commits"] = {
            key: read(folder / "implementation-qasper.json")["commit"]
            for key, folder in (("before", before), ("after", after))
        }
        target = root / "delivery" / (arm + "-live-pair.json")
    write(target, outcomes)
    print(target)


if __name__ == "__main__":
    main()
