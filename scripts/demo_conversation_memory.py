"""Real HTTP acceptance of conversation turns, active-task controls and V5 handoffs."""

import argparse, json, os, shutil, threading, time, uuid, sys, sqlite3
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.web import WorkbenchServer
from reproproof.harness.catalog import Catalog
from reproproof.library import LiteratureLibrary
from reproproof.analyst.model import save


def main(out, which):
    out.mkdir(parents=True, exist_ok=False)
    cat = Catalog(out)
    src = ROOT / "runs/orchestration05-acceptance/dev2/D1/source.csv"
    table = cat.dataset(src, True)
    cat.install(ROOT / "examples/harness/forecast")
    cat.install(ROOT / "examples/research-orchestration/simple-statistics-regression")
    lib = LiteratureLibrary(out / "library.sqlite")
    refs = []
    mirror = (
        ROOT / "runs/harness04-acceptance/evaluation/T2/public-mirror/1810.04805.json"
    )
    if mirror.exists():
        (out / "public-mirror").mkdir()
        shutil.copy2(mirror, out / "public-mirror" / mirror.name)
        record = json.loads(
            (ROOT / "runs/harness04-acceptance/papers/1810.04805.json").read_bytes()
        )
        record.pop("sha256", None)
        refs = ["library:" + lib.ingest([{**record, "authors": []}])["paper_ids"][0]]

    def boot():
        s = WorkbenchServer(ROOT, out, 0)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        s.conversation.limit_calls = 80
        s.conversation.limit_tokens = 128000
        return s

    s = boot()
    http = build_opener(ProxyHandler({}))
    track = []

    def api(path, body=None):
        url = f"http://127.0.0.1:{s.server_port}"
        req = Request(
            url + path,
            data=None
            if body is None
            else json.dumps(body, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json", "Origin": url},
        )
        with http.open(req, timeout=120) as r:
            return json.loads(r.read())

    chat = api("/api/chats", {"title": which + " 科研对话"})["id"]

    def turn(q, rid=None, **options):
        data = dict(
            request_id=rid or uuid.uuid4().hex,
            chat_id=chat,
            question=q,
            mode="agent",
            provider="deepseek",
            network=False,
            sources=[],
            cases=[],
            paper_refs=refs if which == "D1" else [],
            max_actions=8,
            max_experiments=1,
            dataset=None if which == "D1" else table,
            project_review=which == "D3",
        )
        t = time.monotonic()
        result = api("/api/turns", {**data, **options})
        track.append(dict(question=q, receipt=result, seconds=time.monotonic() - t))
        save(out / "trace.json", track)
        return result

    def state():
        return api("/api/conversations/" + chat + "/state")

    def wait(task, expected=None):
        if not task.get("job_id"):
            return None
        for _ in range(1000):
            t = next(t for t in state()["tasks"] if t["id"] == task["job_id"])
            if (
                t["status"]
                in ("failed", "completed", "partial", "cancelled", "interrupted")
                or t["status"] == expected
            ):
                return t
            time.sleep(0.18)
        raise TimeoutError("Task did not reach requested boundary")

    checks = {}
    studies = []
    try:
        if which == "D1":
            checks["identity"] = turn("你好，请问你是谁？")["action"] == "respond"
            checks["concept"] = turn("什么是论文复现？")["action"] == "respond"
            j = turn(
                "请实际读取所选 BERT 论文的可核查正文，找出 BERT-Base 的 hidden size，附上方法段原文。"
            )
            turn("当前进度？", command="status", target=j.get("job_id"))
            t = wait(j)
            if t and t["revision"]:
                studies.append(t)
                x = turn(
                    "继续原来的论文研究。请从同一份正文找出 BERT-Base 的层数并保留出处。"
                )
                t2 = wait(x)
                if t2:
                    studies.append(t2)
        elif which == "D2":
            turn("本项目仅使用CPU，暂不执行。")
            j = turn(
                "请实际读取登记数据表的最后三行，保留选中测量的原始年份、数值与回执。"
            )
            pause = turn("能暂停当前研究吗？", target=j.get("job_id"))
            boundary = wait(j, "paused")
            checks["actually_paused"] = bool(
                boundary and boundary["status"] == "paused"
            )
            turn("什么是留出样本？")
            turn("恢复当前任务", command="resume", target=j.get("job_id"))
            t = wait(j)
            if t:
                studies.append(t)
            turn("以前不删除异常值，因为它们可能是真实水文观测。把这个决定记下来。")
            turn("现在撤销不删除异常值的决定，其他条件不变。")
            x = turn("继续原来的数据表研究，实际读取最初三行，生成一个新的研究版本。")
            t2 = wait(x)
            if t2:
                studies.append(t2)
            answer = turn(
                "请查上一版第1步 selected 字段第一行的年份和数值，并引用旧版回执，不要重新运行。"
            )
            checks["original_read"] = bool(answer.get("evidence"))
            j = turn("请实际再读这张表的最后四行，并保存新版本。")
            rid = uuid.uuid4().hex
            if j.get("job_id"):
                first = turn("取消当前研究", rid, command="cancel", target=j["job_id"])
                second = turn("取消当前研究", rid, command="cancel", target=j["job_id"])
                checks["cancel_retry_same"] = first == second
                checks["cancelled"] = wait(j)["status"] == "cancelled"
        else:
            turn("本项目限定只用CPU。先记住条件，不要开始实验。")
            turn("当前条件改为前70%训练，主指标为RMSE，保留CPU约束。请记下来。")
            j = turn(
                "请实际执行多模块 Pi 项目：在登记的 Nile 表上以 year 预测 volume，用最小二乘库比较带截距和强制过原点拟合，沿用已登记的训练比例和主指标。交付代码、独立评分和审查回执。"
            )
            if j.get("job_id"):
                turn(
                    "之后的版本将主指标替换为MAE；已启动的实验保持原协议。先不要再运行。"
                )
                t = wait(j)
                if t:
                    studies.append(t)
        before = state()
        s.shutdown()
        s.server_close()
        s = boot()
        after = state()
        checks["restart_state"] = (
            before["items"] == after["items"] and before["version"] == after["version"]
        )
        checks["restart_messages"] = bool(api("/api/chats/" + chat)["messages"])
        for t in studies:
            if t.get("revision"):
                path = out / "deep-research" / t["sid"] / t["revision"]
                r = json.loads((path / "research_summary.json").read_bytes())
                t["report"] = str(path / "research_report.md")
                t["levels"] = {
                    p["title"]: p["access_level"] for p in r["papers"].values()
                }
                if which == "D3":
                    for f in path.glob("experiment/*/delivery/run-spec.json"):
                        v = json.loads(f.read_bytes())
                        t["package"] = str(f.parent.parent / "project.zip")
                        t["protocol"] = v["protocol"]
                        checks["worker_binding"] = (
                            v["protocol"]["primary"] == "RMSE"
                            and ".7" in v["protocol"]["split"]
                        )
                        checks["late_version"] = after["version"] > t["state_version"]
        if which == "D1":
            checks["body_read_twice"] = (
                len(studies) == 2
                and all("fulltext" in t.get("levels", {}).values() for t in studies)
                and studies[0]["sid"] == studies[1]["sid"]
            )
        if which == "D2":
            checks["distinct_versions"] = (
                len(studies) >= 2
                and studies[0]["sid"] == studies[1]["sid"]
                and studies[0]["revision"] != studies[1]["revision"]
            )
        save(
            out / "receipt.json",
            dict(chat=chat, checks=checks, studies=studies, state=after),
        )
        print(which, checks, flush=True)
    finally:
        s.shutdown()
        s.server_close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--case", choices=["D1", "D2", "D3"], required=True)
    a = p.parse_args()
    main(a.out.resolve(), a.case)
