"""Run a deterministic process-interruption check on the installed workbench."""

import argparse, json, os, subprocess, sys, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst import service
from reproproof.harness.recovery import resume
from reproproof.analyst.model import Meter, save
from reproproof.harness.catalog import Catalog


def run(work, source, interrupt):
    if interrupt:
        ids = json.loads((work / "identity.json").read_bytes())
        cat = Catalog(work)
        data = cat.dataset(source, True)

        def fail(event):
            save(work / "last-event.json", event)
            os._exit(73)

        service.start_research(
            dict(
                question="逐次读取登记表第1至第5个不同的前缀",
                mode="harness",
                corpus_mode="provided",
                model_profile="local",
                harness={"dataset": data},
                conversation_state={
                    "state_version": 1,
                    "request_id": ids["request"],
                    "items": [],
                },
            ),
            work,
            session_id=ids["session"],
            meter=Meter("local", {}),
            progress=fail,
        )
        raise RuntimeError("Fault injection did not interrupt the worker")
    work.mkdir(parents=True, exist_ok=False)
    ids = dict(session=uuid.uuid4().hex, request=uuid.uuid4().hex)
    save(work / "identity.json", ids)
    proc = subprocess.run(
        [
            sys.executable,
            __file__,
            "--out",
            str(work),
            "--source",
            str(source),
            "--interrupt",
        ]
    )
    if proc.returncode != 73:
        raise RuntimeError("Unexpected child process status")
    cp = next(
        (work / "deep-research" / ids["session"]).glob("rev-*/harness-checkpoint.json")
    )
    before = json.loads(cp.read_bytes())["records"][0]["ref"]
    args = (work, ids["session"], cp.parent.name, ids["request"])
    result = resume(*args, Meter("local", {}), None)
    again = resume(*args, Meter("local", {}), None)
    records = result["harness"]["actions"]
    ok = (
        len(records) == 5
        and records[0]["ref"] == before
        and len({r["ref"] for r in records}) == 5
        and result["session_ref"] == again["session_ref"]
    )
    save(
        work / "replay.json",
        dict(
            ok=ok,
            exit_code=proc.returncode,
            version=result["revision"],
            initial_ref=before,
            steps=[r["ref"] for r in records],
            same_published_ref=result["session_ref"] == again["session_ref"],
        ),
    )
    if not ok:
        raise ValueError("Checkpoint replay mismatch")
    print("Verified", len(records), "accepted observations and idempotent restart")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--interrupt", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    run(a.out.resolve(), a.source.resolve(), a.interrupt)
