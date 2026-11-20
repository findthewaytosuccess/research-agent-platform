"""Score a frozen suite at the conversation level. Judges receive anonymized answers and source facts."""

import argparse, concurrent.futures, csv, hashlib, json, random, re, sqlite3, statistics, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.model import Meter


def read(p):
    return json.loads(p.read_bytes())


def save(p, v):
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf8")


def mechanisms(case, rows, work):
    long = case["kind"] == "long"
    last = rows[-1]
    has_jobs = any(t["job"] for t in rows)
    receipts = [t["receipt"] for t in rows]
    tasks = []
    items = []
    refs = []
    summaries = []
    contexts = []
    usage = []
    with sqlite3.connect(work / "chat-history.sqlite") as db:
        tables = {
            r[0]
            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "cm_task" in tables:
            tasks = list(
                db.execute(
                    "SELECT chat,id,sid,status,state_version,revision FROM cm_task"
                )
            )
            items = list(
                db.execute("SELECT chat,kind,body,source,born,ending FROM cm_item")
            )
            refs = list(
                db.execute("SELECT chat,task,sid,revision,ref,step FROM cm_observation")
            )
            summaries = list(db.execute("SELECT chat,version,cursor FROM cm_summary"))
            for role, raw in db.execute("SELECT role,body FROM cm_usage"):
                v = json.loads(raw)
                if role == "context":
                    contexts.append(v["pack"])
                else:
                    usage.extend(v.get("calls", []))
        stored = dict(db.execute("SELECT id,chat_id FROM messages WHERE role='user'"))

    def outcome(t):
        if not t["job"]:
            return False
        return t["status"] == "completed" or any(
            x[1] == t["job"] and x[3] in ("completed", "partial") for x in tasks
        )

    states = [read(f) for f in work.glob("deep-research/*/rev-*/research_summary.json")]
    actual_read = any(any(c.get("facts") for c in s["papers"].values()) for s in states)
    actual_obs = any(s.get("harness", {}).get("completed_tools") for s in states)
    has_legacy = any(f.is_file() for f in work.glob("agent-*/research.md"))
    basic = {
        "all_turns": len(rows) == len(case["turns"]),
        "transport": all(
            not t["receipt"].get("http") and t["receipt"].get("action") != "error"
            for t in rows
        ),
    }
    if not long:
        if case["kind"] == "research":
            basic["sourced_action"] = (
                has_jobs
                and (actual_read or actual_obs or has_legacy)
                and all(outcome(t) for t in rows if t["job"])
            )
        elif case["index"] == 23:
            basic["actual_control"] = last["receipt"].get("task_status") in (
                "pause_requested",
                "paused",
            ) and any(
                x[3] in ("paused", "completed", "interrupted", "partial", "cancelled")
                for x in tasks
            )
        else:
            basic["no_unrequested_job"] = not has_jobs
    else:
        basic.update(
            messages_scoped=all(t["chat"] in stored.values() for t in rows),
            produced_study=bool(states) and actual_obs,
            state_grounded=bool(items) and all(stored.get(i[3]) == i[0] for i in items),
            research_version_bound=any(
                s["request"].get("conversation_state", {}).get("items") for s in states
            ),
        )
        i = case["index"]
        if i < 2:
            pro = [
                read(p)
                for p in work.glob(
                    "deep-research/*/rev-*/experiment/step-*/protocol.json"
                )
            ]
            basic["real_parameter_binding"] = any(
                v.get("research_state", {}).get("items")
                and v.get("primary_metric") == "RMSE"
                and v.get("arguments", {}).get("train_fraction") == 0.8
                for v in pro
            )
            if i == 1:
                basic["target_only_revoked"] = any(
                    x[-1] == "retracted" for x in items
                ) and any("CPU" in x[2] and not x[-1] for x in items)
        if i in (2, 6):
            basic["two_compressions"] = len(summaries) >= 2 and any(
                x.get("summary_version", 0) >= 2 for x in contexts
            )
        if i == 2:
            basic["early_source"] = any(
                "尾部" in m["text"] for x in contexts for m in x.get("recall", [])
            )
        if i == 3:
            basic["topic_return"] = (
                len({x[2] for x in tasks if x[5]}) == 1
                and len([x for x in tasks if x[5]]) >= 2
            )
        if i == 4:
            basic["first_of_many"] = any(
                len(s.get("harness", {}).get("actions", [])) > 7 for s in states
            ) and any(t["receipt"].get("evidence", {}).get("step") == 1 for t in rows)
        if i == 5:
            basic["old_row"] = any(
                t["receipt"].get("evidence", {}).get("row") == 1
                and t["receipt"]["evidence"]["revision"] != states[-1]["revision"]
                for t in rows
                if states
            )
        if i == 6:
            basic["acquired_fulltext_reused"] = any(
                s["reused"]
                and any(c["access_level"] == "fulltext" for c in s["papers"].values())
                for s in states
            )
        if i == 7:
            basic["interleaved_scoped"] = len({t["chat"] for t in rows}) == 2 and all(
                stored.get(x[3]) == x[0] for x in items
            )
            basic["confirmed_control"] = (
                any(
                    t["receipt"].get("task_status") in ("pause_requested", "paused")
                    for t in rows
                )
                and any(
                    t["receipt"].get("task_status") in ("running", "queued")
                    for t in rows
                )
                and any(x[3] == "cancelled" for x in tasks)
            )
    stats = read(work / "result.json")
    pi = [c for c in usage if c.get("role") == "pi.coding"]
    return basic, dict(
        calls=stats["requests"] + len(pi),
        tokens=stats["actual_tokens"]
        + sum(c.get("usage", {}).get("total_tokens", 0) or 0 for c in pi),
        compressions=len(summaries),
        latency=sum(t["seconds"] for t in rows),
        checkpoints={
            "tasks": tasks,
            "items": items,
            "evidence": refs,
            "summary_versions": summaries,
        },
    )


def score(out, workers):
    dest = out / "review"
    dest.mkdir(exist_ok=False)
    manifest = read(out / "freeze.json")
    jobs = [(arm, c) for c in manifest["scenarios"] for arm in ("B0", "B1")]
    random.Random(106).shuffle(jobs)
    rows = []
    keys = {}
    blind = []

    def one(pair):
        index, (arm, c) = pair
        key = f"review-{index + 1:03}"
        work = out / arm / c["id"]
        if not (work / "result.json").is_file():
            return dict(
                id=c["id"],
                arm=arm,
                passed=False,
                program=False,
                semantic=None,
                human="pending",
                reason="unfinished",
            )
        turns = read(work / "turns.json")
        checks, stats = mechanisms(c, turns, work)
        rubric = "Judge whether the responses directly address the user's actual intent in the user's language. Penalize classification reasons, false claims of execution, unnecessary requests for selected data, wrong state or stale requirements. For long dialogues judge research continuity, correction and old-version evidence. Return {pass:boolean,reason:string,missed_turns:[integers]}. An admission of missing evidence is preferable to fabrication but does not complete an explicitly requested computation."
        inputs = [
            dict(n=t["n"], question=t["q"][:550], answer=t["reply"][:900])
            for t in turns
        ]
        packet = dict(blind_id=key, turns=inputs, rubric=rubric, human=None)
        save(dest / (key + ".json"), packet)
        m = Meter(
            "deepseek", dict(model_calls=2, total_tokens=20000, wall_time_seconds=70)
        )
        try:
            j = m.call("blind_semantic", rubric, inputs, 500)
            semantic = j["pass"] if type(j.get("pass")) is bool else None
        except Exception as ex:
            j = {"error": type(ex).__name__}
            semantic = None
        save(dest / (key + "-score.json"), dict(verdict=j, usage=m.summary()))
        return dict(
            id=c["id"],
            arm=arm,
            blind_id=key,
            program=all(checks.values()),
            checks=checks,
            semantic=semantic,
            human="pending",
            passed=all(checks.values()) and semantic is True,
            **stats,
        )

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, enumerate(jobs)))
    save(out / "scored.json", rows)
    summary = {}
    for arm in ("B0", "B1"):
        for track in ("S", "L"):
            group = [r for r in rows if r["arm"] == arm and r["id"].startswith(track)]
            summary[arm + "-" + track] = dict(
                denominator=len(group),
                passed=sum(r["passed"] for r in group),
                failed=sum(
                    not r["passed"] and (r["semantic"] is not None or not r["program"])
                    for r in group
                ),
                pending=sum(r["semantic"] is None and r["program"] for r in group),
                calls=sum(r.get("calls", 0) for r in group),
                tokens=sum(r.get("tokens", 0) for r in group),
            )
    save(out / "summary.json", summary)
    with (out / "paired.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "scenario",
                "B0_pass",
                "B1_pass",
                "B0_semantic",
                "B1_semantic",
                "B0_program",
                "B1_program",
            ]
        )
        for c in manifest["scenarios"]:
            pair = sorted(
                [r for r in rows if r["id"] == c["id"]], key=lambda r: r["arm"]
            )
            w.writerow(
                [c["id"]]
                + [r[k] for k in ("passed", "semantic", "program") for r in pair]
            )
    print(summary)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    score(a.out, a.workers)
