"""Exercise real pause/resume and pin RMSE then MAE to distinct forecast revisions."""

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.web import WorkbenchServer
from reproproof.harness.catalog import Catalog
from reproproof.analyst.model import save


def run(out, source):
    out.mkdir(parents=True, exist_ok=False)
    cat = Catalog(out)
    key = cat.dataset(source, True)
    cat.install(ROOT / "examples/harness/forecast")
    server = WorkbenchServer(ROOT, out, 0)
    chat = server.chat_store.create("年度流量预测与指标修订")["id"]
    trace = []

    def turn(question, **extra):
        opts = dict(
            chat_id=chat,
            request_id=uuid.uuid4().hex,
            provider="deepseek",
            question=question,
            mode="agent",
            dataset=key,
            network=False,
            paper_refs=[],
            sources=[],
            cases=[],
        )
        result = server.conversation.turn({**opts, **extra})
        trace.append(dict(question=question, result=result))
        save(out / "trace.json", trace)
        return result

    def wait(job, states):
        for _ in range(1100):
            v = next(t for t in server.conversation.mem.tasks(chat) if t["id"] == job)
            if v["status"] in states or v["status"] in (
                "failed",
                "partial",
                "cancelled",
                "completed",
            ):
                return v
            time.sleep(0.2)
        raise TimeoutError("action boundary timeout")

    def study(goal, target=None):
        req = dict(
            question=goal,
            materials=[],
            model_profile="deepseek",
            mode="harness",
            corpus_mode="provided",
            harness={"dataset": key, "tools": ["chronology.reference.compare"]},
        )
        return turn(goal, target=target, _explicit_study=req)

    try:
        welcome = turn("你是谁？")
        clause = "使用RMSE作为主指标"
        turn(clause, edit=[dict(op="add", quote=clause, kind="decision")])
        goal = "在登记的年度流量表上比较上一年持续值与前三年中位数，按当前主指标在最后20%评价，提交逐年预测。"
        first = study(goal)
        jid = first["job_id"]
        # Wait for dispatch, then control the actual task at a supported boundary.
        active = wait(jid, {"running"})
        while_running = turn("你是谁？")
        turn("暂停当前研究", command="pause", target=jid)
        paused = wait(jid, {"paused"})
        status = turn("当前进度？")
        hello = turn("你好")
        old = server.conversation.mem.state(chat)["items"][0]
        text = "后续主指标替换为MAE"
        turn(
            text,
            edit=[dict(op="replace", target=old["id"], kind=old["kind"], quote=text)],
        )
        turn("继续当前研究", command="resume", target=jid)
        v1 = wait(jid, {"completed"})
        second = study(
            "延续原研究，按更新后的主指标重新评价同两种预测，并交付新版本。", jid
        )
        v2 = wait(second["job_id"], {"completed"})
        protocol = []
        for t in (v1, v2):
            folder = out / "deep-research" / t["sid"] / t["revision"]
            verified = [
                p
                for p in folder.glob("experiment/step-*/observation.json")
                if (p.parent / "runtime/verification.json").exists()
            ]
            if not verified:
                raise ValueError("No verified forecast")
            p = verified[-1]
            protocol.append(
                dict(
                    revision=t["revision"],
                    metric=json.loads(p.read_bytes())["metric"],
                    state_version=t["state_version"],
                    file=str(p),
                    verification=str(p.parent / "runtime/verification.json"),
                )
            )
        third = study("另作一次同方法预测，用于核对取消回执。")
        token = uuid.uuid4().hex
        one = turn(
            "取消这项任务", request_id=token, command="cancel", target=third["job_id"]
        )
        two = turn(
            "取消这项任务", request_id=token, command="cancel", target=third["job_id"]
        )
        cancelled = wait(third["job_id"], {"cancelled"})
        checks = dict(
            identity=welcome["action"] == "respond",
            chat_during_research=active["status"] == "running" and while_running["action"] == "respond",
            paused=paused["status"] == "paused",
            chat_while_paused=hello["action"] == "respond",
            status=status.get("task_status") == "paused",
            cancelled=cancelled["status"] == "cancelled",
            retry_same=one == two,
            revision_binding=v1["sid"] == v2["sid"]
            and v1["revision"] != v2["revision"]
            and [v["metric"] for v in protocol] == ["RMSE", "MAE"],
        )
        save(
            out / "receipt.json",
            dict(
                chat=chat,
                checks=checks,
                revisions=protocol,
                state=server.conversation.state(chat),
            ),
        )
        print(checks, flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--source", type=Path, required=True)
    a = p.parse_args()
    run(a.out.resolve(), a.source.resolve())
