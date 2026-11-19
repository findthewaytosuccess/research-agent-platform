"""Paired, single-pass B0/B1 evaluation. Judge labels are opened only by the final scorer."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import os
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.model import Meter, BudgetError, save

BUDGET = dict(
    model_calls=14,
    total_tokens=60000,
    search_requests=0,
    papers_to_read=8,
    wall_time_seconds=200,
    pilot_queries=0,
)
LENGTH = 3000
RUBRIC = [
    "具体问题与缺口",
    "机制明确",
    "可证伪预测（必要）",
    "竞争解释",
    "对照可区分解释（必要）",
    "对照及消融合理",
    "指标、划分、随机性与预算可执行（必要）",
    "资源适配与失败解释",
]


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def worker(manifest, arm, index, dest, extension):
    # Worker input contains questions, choices and available corpus IDs, never evaluator labels.
    m = load(manifest)
    row = m["questions"][index]
    qid = row["id"]
    root = Path(m["library_root"])
    refs = m["contexts"][qid]
    instruction = m["extensions"].get(qid) if extension else ""
    dest = Path(dest)
    dest.mkdir(exist_ok=False)
    meter = Meter(m["profile"], m["budget"])
    result = dict(
        id=qid,
        arm=arm,
        extension=extension,
        answer="",
        choice=None,
        status="abstained",
        model=m["profile"],
        refs=refs,
        reason="",
        protocol=None,
    )
    try:
        if not refs:
            raise ValueError("no_available_sources")
        from reproproof.library import LiteratureLibrary

        catalog = LiteratureLibrary(root / "library.sqlite")
        for ref in refs:
            if catalog.get(ref[8:]).get("content_sha256") != m["versions"][ref]:
                raise ValueError("snapshot_changed")
        question = row["question"] + (
            "\nChoices: " + json.dumps(row["options"], ensure_ascii=False) if "options" in row else ""
        )
        question = "Use the selected papers and give a grounded answer with evidence. " + question
        if extension:
            question += "\n" + instruction
        if len(question) > 1600:
            raise ValueError("shared_input_limit")
        if arm == "B0":
            import reproproof

            snapshot = Path(m["baseline_dir"])
            reproproof.__path__.insert(0, str(snapshot / "reproproof"))
            import reproproof.planner as planner

            transport = planner.live_client
            from reproproof.rag import RagStore

            original = RagStore.__init__

            def cached(self, *args, **kwargs):
                kwargs["cache_dir"] = ROOT / ".cache/embeddings"
                original(self, *args, **kwargs)

            RagStore.__init__ = cached

            def factory(provider, **opts):
                model, _ = transport(provider, **opts)
                history = []

                def respond(messages):
                    remaining = meter.remaining()
                    reserve = len(json.dumps(messages, ensure_ascii=False).encode()) + 128
                    cap = min(
                        opts.get("max_tokens", 1200), meter.limit["total_tokens"] - meter.tokens - reserve
                    )
                    if cap < 128 or remaining < 1 or len(meter.calls) >= meter.limit["model_calls"]:
                        raise BudgetError("B0")
                    configured, actual = transport(
                        provider,
                        **{
                            **opts,
                            "max_tokens": cap,
                            "thinking": False,
                            "timeout_seconds": min(75, int(remaining)),
                            "temperature": 0.0,
                        },
                    )
                    t = time.monotonic()
                    rec = {"role": "B0_agent", "model": configured}
                    meter.calls.append(rec)
                    try:
                        return actual(messages)
                    finally:
                        x = actual.calls[-1] if actual.calls else {}
                        usage = x.get("usage") or {}
                        rec.update(
                            usage=usage,
                            seconds=time.monotonic() - t,
                            status=x.get("status"),
                            model=x.get("model", configured),
                        )
                        meter.tokens += usage.get("total_tokens", reserve + cap)
                        history.append(rec.copy())

                respond.calls = history
                return model, respond

            planner.live_client = factory
            from reproproof.agent import run_agent

            assert Path(run_agent.__code__.co_filename).is_relative_to(snapshot)
            # Each arm sees the same library versions; unused records are not selected.
            work = dest.parent / ("B0-" + str(index)) if extension else dest
            if not extension:
                with sqlite3.connect(
                    (root / "library.sqlite").as_uri() + "?mode=ro", uri=True
                ) as src, sqlite3.connect(work / "library.sqlite") as dst:
                    src.backup(dst)
            conversation = []
            if extension and (work / "outcome.json").exists():
                prev = load(work / "outcome.json")
                conversation = [
                    {"role": "user", "content": row["question"][:1500]},
                    {"role": "assistant", "content": prev["answer"][:1500]},
                ]
            r = run_agent(
                question,
                work,
                provider=m["profile"],
                intent_provider="model",
                embedding=m["baseline_embedding"],
                network=False,
                project_id="eval-" + str(index),
                conversation=conversation,
                paper_refs=refs,
                source_scope="selected",
                paper_limit=min(8, max(1, len(refs))),
                max_rounds=2,
                max_experiments=0,
            )
            study = Path(r["study_dir"])
            synth = load(study / "synthesis.json") if (study / "synthesis.json").is_file() else {}
            output = (
                json.dumps(synth, ensure_ascii=False)
                if synth
                else Path(r["report"]).read_text(encoding="utf8")
            )
            result.update(
                engine_status=r["status"],
                report=r["report"],
                protocol=synth.get("hypotheses") if extension else None,
            )
        else:
            from reproproof.analyst.service import start_research, continue_research

            if extension and m.get("parents", {}).get(qid):
                r = continue_research(root, m["parents"][qid], instruction, budget=m["budget"], meter=meter)
            else:
                r = start_research(
                    dict(
                        question=question,
                        materials=refs,
                        model_profile=m["profile"],
                        mode="research",
                        corpus_mode="provided",
                        budget=m["budget"],
                    ),
                    root,
                    meter=meter,
                )
            output = json.dumps(r["findings"], ensure_ascii=False)
            result.update(
                engine_status=r["status"],
                report=r["report"],
                session=r["session_id"],
                protocol=r["protocol"] if extension else None,
                changes=r["changes"],
            )
        # Same presentation budget and non-oracle answer extraction for both arms.
        if result["engine_status"] not in ("completed", "proposed"):
            raise ValueError("engine_partial_or_abstained")
        final = meter.call(
            "shared_answer_format",
            "Render only the findings already present in the supplied result, without external knowledge. Return {answer:string,choice:string or null}. For a multiple-choice item, return the exact matching offered option ONLY if supported; otherwise null. Do not derive a new answer from the question. For a long question retain source identifiers, uncertainty and conditions. Max 3000 characters.",
            {"question": question, "result": output[:12000]},
            650,
        )
        result.update(
            answer=str(final["answer"])[: m["length"]], choice=final.get("choice"), status="answered"
        )
        if "options" in row and result["choice"] not in row["options"]:
            result["status"] = "abstained"
            result["choice"] = None
    except Exception as e:
        result["reason"] = type(e).__name__ + ":" + str(e)[:140]
    result["usage"] = meter.summary()
    save(dest / "outcome.json", result)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--manifest", required=True, type=Path)
    p.add_argument("--baseline", default="B0")
    p.add_argument("--candidate", default="B1")
    p.add_argument("--out", type=Path)
    p.add_argument("--worker", choices=("B0", "B1"))
    p.add_argument("--index", type=int)
    p.add_argument("--extension", action="store_true")
    a = p.parse_args()
    manifest = a.manifest.resolve()
    m = load(manifest)
    if a.worker:
        return worker(manifest, a.worker, a.index, a.out, a.extension)
    if (a.baseline, a.candidate) != ("B0", "B1"):
        raise ValueError("Select B0/B1")
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    rows = m["questions"]
    ids = m["extensions"]

    def launch(item):
        arm, i, extension, path = item
        row = rows[i]
        folder = out / (("follow-" if extension else "") + arm + "-" + str(i))
        cmd = [
            sys.executable,
            __file__,
            "--manifest",
            str(path),
            "--worker",
            arm,
            "--index",
            str(i),
            "--out",
            str(folder),
        ] + (["--extension"] if extension else [])
        try:
            with (out / (folder.name + ".log")).open("wb") as log:
                subprocess.run(
                    cmd,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"},
                    timeout=m["budget"]["wall_time_seconds"] + 10,
                )
            return load(folder / "outcome.json")
        except (ValueError, OSError, subprocess.TimeoutExpired):
            return dict(
                id=row["id"],
                arm=arm,
                extension=extension,
                status="failed",
                reason="process_error_or_timeout",
                answer="",
                choice=None,
                usage={},
                protocol=None,
            )

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(
            ex.map(launch, [(arm, i, False, manifest) for i in range(len(rows)) for arm in ("B0", "B1")])
        )
        m["parents"] = {r["id"]: r["session"] for r in results if r.get("session") and r["arm"] == "B1"}
        follow_manifest = out / "follow-manifest.json"
        save(follow_manifest, m)
        extended = list(
            ex.map(
                launch,
                [
                    (arm, i, True, follow_manifest)
                    for i, row in enumerate(rows)
                    if row["id"] in ids
                    for arm in ("B0", "B1")
                ],
            )
        )
    gold = load(manifest.parent / "eval-judge-only.json")
    save(out / "outcomes.json", results)
    save(out / "extension-outcomes.json", extended)
    rnd = random.Random(42)
    review = []
    key = []
    scores = {}
    for r in results:
        if "ideal" in gold[r["id"]]:
            r["correct"] = r.get("choice") == gold[r["id"]]["ideal"]
    for arm in ("B0", "B1"):
        group = [r for r in results if r["arm"] == arm]
        lit = [r for r in group if "correct" in r]
        scores[arm] = dict(
            total=len(group),
            answered=sum(r["status"] == "answered" for r in group),
            lit_denominator=len(lit),
            lit_correct=sum(r["correct"] for r in lit),
            lit_abstentions=sum(r["choice"] is None for r in lit),
            tokens=sum(r["usage"].get("charged_tokens", 0) for r in group),
            calls=sum(r["usage"].get("model_calls", 0) for r in group),
            seconds=sum(r["usage"].get("seconds", 0) for r in group),
        )
    for group, kind in [(results, "original"), (extended, "protocol")]:
        for row in rows:
            pair = [r for r in group if r["id"] == row["id"]]
            rnd.shuffle(pair)
            for r in pair:
                serial = f"review-{len(review)+1:03d}"
                key.append([serial, r["arm"], r["id"], kind])
                review.append(
                    dict(
                        blind_id=serial,
                        task=kind,
                        question=row["question"]
                        + ("\n" + ids.get(row["id"], "") if kind == "protocol" else ""),
                        answer=r["answer"],
                        design=r.get("protocol") if kind == "protocol" else None,
                        reference=gold[row["id"]],
                        rubric=(
                            RUBRIC
                            if kind == "protocol"
                            else "Check each sampled factual sentence against the original source; rate gold coverage and entailment separately."
                        ),
                        scores=None,
                    )
                )
    save(out / "reviewer-packet.json", review)
    save(out / "sealed-key.json", key)
    save(out / "scores.json", scores)
    with (out / "paired.csv").open("w", encoding="utf8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "domain", "B0_status", "B1_status", "B0_correct", "B1_correct", "difference"])
        for row in rows:
            b, c = [
                next(r for r in results if r["id"] == row["id"] and r["arm"] == arm) for arm in ("B0", "B1")
            ]
            w.writerow(
                [
                    row["id"],
                    row["domain"],
                    b["status"],
                    c["status"],
                    b.get("correct"),
                    c.get("correct"),
                    int(c["correct"]) - int(b["correct"]) if "correct" in b else None,
                ]
            )
    print(json.dumps(scores, indent=2))


if __name__ == "__main__":
    main()
