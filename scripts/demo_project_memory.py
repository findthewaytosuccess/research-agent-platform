"""Replay project memory with DeepSeek via FastAPI and a public synthetic CPU experiment."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import secrets
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from reproproof.api import create_app  # noqa: E402
from reproproof.auth.config import Settings  # noqa: E402
from reproproof.harness.catalog import Catalog  # noqa: E402


def replay(client, out, audit, authenticated):
    def api(method, route, **args):
        response = client.request(method, "/api/" + route, **args)
        response.raise_for_status()
        return response.json()

    def turn(chat, question, **options):
        return api(
            "POST",
            "turns",
            json=dict(
                chat_id=chat,
                question=question,
                request_id=uuid.uuid4().hex,
                mode="agent",
                provider="deepseek",
                sources=[],
                cases=[],
                max_actions=3,
                max_experiments=0,
                **options,
            ),
        )

    workspace = out
    if authenticated:
        key = os.getenv("DEEPSEEK_API_KEY") or os.environ["DEEPSEEK_APIKEY"]
        identity = api("POST", "auth/api-key/login", json={"apiKey": key})["user"]
        workspace = out / "users" / identity["principalId"]
    project = api("POST", "library/folders", json={"name": "公开合成测站"})["id"]
    chats = [
        api("POST", "chats", json={"project_id": project, "title": name})["id"]
        for name in ("项目登记", "实验执行", "独立回查")
    ]
    source, runner, reader = chats
    turn(source, "项目约定：主指标=RMSE")
    turn(source, "项目约定：训练比例=前七成用于训练")
    fact = "本项目合成测站的代号是 Cedar-47。"
    origin = turn(source, fact, edit=[dict(kind="decision", op="add", quote=fact)])[
        "user_id"
    ]
    recall = turn(
        reader,
        "这个项目早先为合成测站登记的代号是什么？请查项目记忆，给出用户原话和来源消息编号。",
    )
    events = api(
        "GET", f"conversations/{reader}/trace", params={"run": recall["request_id"]}
    )["events"]
    audit["recall"] = dict(
        action=recall["action"],
        reply=recall["reply"],
        evidence=recall.get("evidence"),
        model_calls=[e["payload"] for e in events if e["kind"] == "model"],
        note_ids=[
            e["payload"]["notes"]
            for e in events
            if e["kind"] == "project_memory.recalled"
        ],
    )
    assert "Cedar-47" in recall["reply"] and origin in recall["reply"], (
        "Cross-chat recall lacks its original source"
    )
    assert audit["recall"]["model_calls"], "No provider usage for recall"
    data = out / "public-synthetic.csv"
    with data.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time", "reading"])
        writer.writerows(
            (i, 3 * i + 7 + 2 * (i >= 14 and i % 2 == 1)) for i in range(20)
        )
    dataset = Catalog(workspace).dataset(data, public=True)
    for expected in ("RMSE", "MAE"):
        if expected == "MAE":
            turn(source, "本项目的主指标改为MAE")
        q = "请用 time 预测 reading，在 CPU 运行一元线性回归。按本项目已登记的训练比例与主指标报告。"
        job = api(
            "POST",
            "conversation-study",
            json={
                "chat_id": runner,
                "request_id": uuid.uuid4().hex,
                "request": {
                    "question": q,
                    "mode": "harness",
                    "model_profile": "deepseek",
                    "corpus_mode": "provided",
                    "harness": {"dataset": dataset, "tools": ["python.ols"]},
                    "budget": {
                        "total_tokens": 64000,
                        "model_calls": 16,
                        "wall_time_seconds": 240,
                    },
                },
            },
        )
        started = time.monotonic()
        while time.monotonic() - started < 300:
            state = api("GET", f"conversations/{runner}/state")
            task = next((t for t in state["tasks"] if t["id"] == job["id"]), {})
            if task.get("status") in {
                "completed",
                "partial",
                "failed",
                "cancelled",
                "blocked",
            }:
                break
            time.sleep(0.35)
        audit["studies"].append(
            {
                "metric_requested": expected,
                "job": job["id"],
                "status": task.get("status"),
                "elapsed_s": round(time.monotonic() - started, 2),
            }
        )
        result = audit["studies"][-1]
        if not task.get("revision"):
            raise RuntimeError(
                "Study returned no frozen revision: " + str(task.get("progress"))
            )
        sid, rev = job["session_id"], task["revision"]
        state = api("GET", f"deep/{sid}/state", params={"revision": rev})
        result.update(
            session=sid,
            revision=rev,
            state_version=task["state_version"],
            report=state["report"],
            model_calls=state["usage"]["model_calls"],
            tokens=state["usage"]["charged_tokens"],
            models=sorted({v["model"] for v in state["usage"]["calls"]}),
        )
        step = next(
            a
            for a in state["harness"]["actions"]
            if a["tool"] == "python.ols" and a["status"] == "observed"
        )

        def artifact(name):
            return api(
                "GET",
                f"deep/{sid}/experiment/{step['folder']}/{name}.json",
                params={"revision": rev},
            )

        obs, protocol = artifact("observation"), artifact("protocol")
        result.update(
            score=obs["metrics"]["OLS"][expected],
            rows=obs["row_ids"],
            recorded_metric=obs["metric"],
            fields=protocol["conditions"]["fields"],
            step=step["folder"],
            observation=step["ref"],
        )
        assert task["status"] == "completed" and obs["row_ids"] == list(range(14, 20))
        assert obs["metric"] == expected and math.isclose(
            result["score"], math.sqrt(2) if expected == "RMSE" else 1.0
        )
        assert (
            result["fields"]["primary_metric"]["scope"] == "project"
            and result["fields"]["primary_metric"]["sources"][0]["source_turn_id"]
        )
    first, second = audit["studies"]
    assert (
        first["revision"] != second["revision"]
        and first["state_version"] < second["state_version"]
    )
    for row in audit["studies"]:
        detail = api(
            "GET", f"conversations/{reader}/project-memory", params={"ref": row["job"]}
        )["detail"]
        assert detail["revision"] == row["revision"] and any(
            x["ref"] == row["observation"] for x in detail["observations"]
        )
        old = api(
            "GET",
            f"deep/{row['session']}/experiment/{row['step']}/observation.json",
            params={"revision": row["revision"]},
        )
        assert (
            old["metric"] == row["metric_requested"]
            and old["metrics"]["OLS"][old["metric"]] == row["score"]
        )
    audit["both_observations_reopened"] = True
    step_number = int(first["step"].split("-")[1])
    read = turn(
        reader,
        f"请回查项目记忆编号 {first['job']} 的冻结实验。读取第 {step_number} 步的字段 metrics/OLS/RMSE，给出数值和工件引用。",
    )
    trace = api(
        "GET", f"conversations/{reader}/trace", params={"run": read["request_id"]}
    )["events"]
    evidence = read.get("evidence") or {}
    audit["frozen_read"] = dict(
        action=read["action"],
        reply=read["reply"],
        evidence=evidence,
        model_calls=[e["payload"] for e in trace if e["kind"] == "model"],
    )
    assert (
        evidence.get("revision") == first["revision"]
        and evidence.get("artifact_ref") == first["observation"]
    )
    assert (
        math.isclose(evidence["value"], math.sqrt(2))
        and first["observation"] in read["reply"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "runs" / ("project-memory-" + uuid.uuid4().hex[:10]),
    )
    parser.add_argument(
        "--authenticated-test-db",
        action="store_true",
        help="Use a configured disposable reproproof_chat_test_* MySQL database",
    )
    args = parser.parse_args()
    if not (os.getenv("DEEPSEEK_API_KEY") or os.getenv("DEEPSEEK_APIKEY")):
        parser.error(
            "Configure DEEPSEEK_API_KEY or DEEPSEEK_APIKEY for this real-model replay"
        )
    settings = Settings.from_env() if args.authenticated_test_db else None
    if settings and not settings.database.startswith("reproproof_chat_test_"):
        parser.error("Use an isolated reproproof_chat_test_* database for this replay")
    os.environ.update(
        REPROPROOF_NO_LOCAL_MODELS="1",
        CUDA_VISIBLE_DEVICES="-1",
        REPROPROOF_CHAT_BACKEND="mysql" if settings else "sqlite",
    )
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    audit = {
        "fixture": "public synthetic CPU OLS, 20 rows",
        "backend": "mysql" if settings else "sqlite",
        "studies": [],
        "passed": False,
    }
    app = create_app(
        ROOT,
        out,
        auth_required=bool(settings),
        auth_settings=settings,
        identity_secret=secrets.token_hex(32),
    )
    started = time.monotonic()
    try:
        with TestClient(
            app,
            base_url="http://localhost:8765",
            headers={"Origin": "http://localhost:8765"},
        ) as client:
            replay(client, out, audit, bool(settings))
        audit["passed"] = True
    finally:
        audit["elapsed_s"] = round(time.monotonic() - started, 2)
        output = out / "acceptance.json"
        output.write_text(
            json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(output)


if __name__ == "__main__":
    main()
