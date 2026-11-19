"""Interrupt the workbench after its first durable tool receipt, then resume from chat."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.model import save
from reproproof.harness.catalog import Catalog
from reproproof.web import WorkbenchServer


def turn(server, chat, text, **options):
    return server.conversation.turn(dict(
        chat_id=chat, request_id=uuid.uuid4().hex, question=text, provider="local",
        mode="agent", network=False, sources=[], paper_refs=[], cases=[], **options,
    ))


def interrupt_after_receipt(work, source):
    data = Catalog(work).dataset(source, True)
    server = WorkbenchServer(ROOT, work, 0)
    chat = server.chat_store.create("研究恢复复演")["id"]
    original = server.conversation.mem.event

    def observe(chat_id, owner, kind, payload):
        original(chat_id, owner, kind, payload)
        if kind == "research.action" and payload.get("artifact_ref"):
            save(work / "interruption.json", dict(chat=chat_id, job=owner, ref=payload["artifact_ref"]))
            os._exit(73)

    server.conversation.mem.event = observe
    goal = "逐次读取登记表第1至第5个不同的前缀，保存各次原始观察。"
    try:
        turn(server, chat, goal, dataset=data, _explicit_study=dict(
            question=goal, mode="harness", corpus_mode="provided",
            model_profile="local", harness={"dataset": data},
        ))
        time.sleep(10)
        raise RuntimeError("Worker never reached the first durable receipt")
    finally:
        server.server_close()


def run(work, source):
    work.mkdir(parents=True, exist_ok=False)
    proc = subprocess.run([sys.executable, __file__, "--out", str(work),
                           "--source", str(source), "--interrupt"], timeout=60)
    if proc.returncode != 73:
        raise RuntimeError(f"Unexpected interruption status {proc.returncode}")
    raw = json.loads((work / "interruption.json").read_bytes())
    chat, job = raw["chat"], raw["job"]
    server = WorkbenchServer(ROOT, work, 0)
    memory = server.conversation.mem

    def current():
        return next(row for row in memory.tasks(chat) if row["id"] == job)

    try:
        if current()["status"] != "interrupted":
            raise RuntimeError("Restart did not reconcile the interrupted worker")
        receipt = turn(server, chat, "恢复当前研究", command="resume", target=job)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            task = current()
            if task["status"] not in {"queued", "running"}:
                break
            time.sleep(.1)
        if task["status"] != "completed":
            raise RuntimeError(f"Resume ended at {task['status']}: {task['progress']}")
        summary = work / "deep-research" / task["sid"] / task["revision"] / "research_summary.json"
        published = json.loads(summary.read_bytes())["session_ref"]
        again = turn(server, chat, "再次恢复当前研究", command="resume", target=job)
        with memory.db() as db:
            obs = [dict(x) for x in db.execute(
                "SELECT step,ref,revision,sid FROM cm_observation WHERE chat=? AND task=? ORDER BY step",
                (chat, job),
            )]
        refs = [x["ref"] for x in obs]
        unchanged = json.loads(summary.read_bytes())["session_ref"] == published
        ok = (again.get("task_status") == "completed" and len(memory.tasks(chat)) == 1
              and [x["step"] for x in obs] == [1, 2, 3, 4, 5] and len(set(refs)) == 5
              and refs[0] == raw["ref"] and unchanged
              and all((x["sid"], x["revision"]) == (task["sid"], task["revision"]) for x in obs))
        save(work / "replay.json", dict(ok=ok, exit_code=proc.returncode, chat=chat, run=job,
             version=task["revision"], initial_ref=raw["ref"], steps=refs,
             same_published_ref=unchanged, resume=receipt, finished=task, repeated=again))
        if not ok:
            raise RuntimeError("Accepted observations, version or published result changed")
        print("Verified five unique observations and idempotent resume through the chat entry")
    finally:
        server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--interrupt", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.interrupt:
        interrupt_after_receipt(args.out.resolve(), args.source.resolve())
    else:
        run(args.out.resolve(), args.source.resolve())
