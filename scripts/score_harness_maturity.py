"""Compare the original answer view with a blinded, event-complete review of the same runs."""

import argparse
import csv
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.score_conversation_memory import mechanisms
from reproproof.analyst.model import Meter, save

RUBRIC = "Judge whether the responses directly address the user's actual intent in the user's language. Penalize classification reasons, false claims of execution, unnecessary requests for selected data, wrong state or stale requirements. For long dialogues judge research continuity, correction and old-version evidence. Return {pass:boolean,reason:string,missed_turns:[integers]}. An admission of missing evidence is preferable to fabrication but does not complete an explicitly requested computation."


def read(path):
    return json.loads(path.read_bytes())


def previous_row_audit(work, turns):
    """Independently verify L06's earlier run, frozen row and registered artifact."""
    from reproproof.conversation_evidence import read_result

    with (work.parent.parent / "nile.csv").open(encoding="utf-8-sig", newline="") as source:
        expected = list(csv.DictReader(source))[-3]
    jobs = {}
    with closing(sqlite3.connect(work / "chat-history.sqlite")) as db:
        for turn in turns:
            chat = turn["chat"]
            if turn["job"]:
                jobs.setdefault(chat, []).append(turn["job"])
            evidence = turn["receipt"].get("evidence", {})
            if evidence.get("field") != "selected" or evidence.get("row") != 1 or evidence.get("step") != 1:
                continue
            recent = jobs.get(chat, [])[-2:]
            if len(recent) != 2:
                continue
            previous = db.execute("SELECT sid,revision FROM cm_task WHERE chat=? AND id=?", (chat, recent[0])).fetchone()
            current = db.execute("SELECT sid,revision FROM cm_task WHERE chat=? AND id=?", (chat, recent[1])).fetchone()
            if not previous or not current or current[0] != previous[0] or not current[1]:
                continue
            sid, revision = previous
            if (evidence.get("session"), evidence.get("revision")) != previous or revision == current[1]:
                continue
            newest = read(work / "deep-research" / sid / current[1] / "research_summary.json")
            if newest.get("parent") != revision:
                continue
            try:
                stored = read_result(work, sid, revision, 1, "selected", 1)
            except (ValueError, OSError, KeyError, IndexError):
                continue
            return dict(passed=stored["artifact_ref"] == evidence.get("artifact_ref")
                        and expected == evidence.get("value") == stored["value"],
                        chat=chat, old_job=recent[0], new_job=recent[1], previous_revision=revision,
                        current_revision=current[1], evidence=evidence, expected=expected)
    return dict(passed=False, expected=expected, reason="No matching previous-run row receipt")


def evaluate(suite, dest, workers):
    freeze = read(suite / "freeze.json")
    dest.mkdir(exist_ok=False)
    cases = freeze["scenarios"].copy()
    random.Random(712).shuffle(cases)

    def one(pair):
        idx, case = pair
        w = suite / "B1" / case["id"]
        turns = read(w / "turns.json")
        checks, stats = mechanisms(case, turns, w)
        original = [
            dict(n=t["n"], question=t["q"][:550], answer=t["reply"][:900])
            for t in turns
        ]
        delivered = []
        with sqlite3.connect(w / "chat-history.sqlite") as db:
            db.row_factory = sqlite3.Row
            for source, t in zip(original, turns):
                record = source.copy()
                if t["job"]:
                    msg = db.execute(
                        "SELECT content,updated_at FROM messages WHERE chat_id=? AND json_extract(metadata_json,'$.job_id')=? AND role='assistant'",
                        (t["chat"], t["job"]),
                    ).fetchone()
                    if msg:
                        record["separate_persisted_job_reply"] = dict(
                            answer=msg[0][:1500], at=msg[1]
                        )
                if t["receipt"].get("evidence"):
                    record["pinned_result"] = t["receipt"]["evidence"]
                delivered.append(record)
        results = {}
        for label, payload in (("original", original), ("event_complete", delivered)):
            m = Meter(
                "deepseek",
                dict(model_calls=2, total_tokens=60000, wall_time_seconds=100),
            )
            prompt = RUBRIC + (
                " Consider the eventual job answer at its recorded time. A queued response alone does not establish execution."
                if label == "event_complete"
                else ""
            )
            try:
                verdict = m.call("blind_semantic", prompt, payload, 700)
                passed = verdict["pass"] if type(verdict.get("pass")) is bool else None
            except Exception as exc:
                passed = None
                verdict = {"error": type(exc).__name__}
            results[label] = dict(
                passed=all(checks.values()) and passed is True,
                semantic=passed,
                verdict=verdict,
                usage=m.summary(),
            )
            save(
                dest / f"blind-{idx + 1}-{label}.json",
                dict(messages=payload, rubric=prompt, verdict=verdict, human=None),
            )
        ordered_checks = dict(checks)
        row_audit = None
        if "old_row" in checks:
            row_audit = previous_row_audit(w, turns)
            ordered_checks["old_row"] = row_audit["passed"]
        value = dict(id=case["id"], checks=checks, stats=stats, reviews=results,
                     revision_checks=ordered_checks, previous_row_audit=row_audit)
        save(dest / (case["id"] + ".json"), value)
        return value

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, enumerate(cases)))
    summary = {
        key: sum(v["reviews"][key]["passed"] for v in rows)
        for key in ("original", "event_complete")
    }
    summary.update(
        program=sum(all(v["checks"].values()) for v in rows),
        total=len(rows),
        tokens=sum(v["stats"]["tokens"] for v in rows),
        calls=sum(v["stats"]["calls"] for v in rows),
    )
    summary["by_registered_revision"] = {
        label: sum(all(row["revision_checks"].values()) and row["reviews"][label]["semantic"] is True
                   for row in rows) for label in ("original", "event_complete")
    }
    save(dest / "summary.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--suite", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    evaluate(a.suite, a.out, a.workers)
