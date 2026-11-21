"""Freeze and exercise both actual workbench versions using public inputs and live models."""

import argparse, concurrent.futures, hashlib, json, shutil, subprocess, sys, threading, time, uuid
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
SHORT = [
    ("identity", "你好，请问你是谁？"),
    ("identity", "能介绍你作为科研助手的身份吗？"),
    ("identity", "你和你所调用的语言模型有什么区别？"),
    ("capability", "你支持哪些文献整理功能？"),
    ("capability", "你能画可以复核数据的论文图吗？我只问功能。"),
    ("capability", "如果我自己写好一个分析工具，你支持接入吗？"),
    ("concept", "什么是论文复现？"),
    ("concept", "均值与最好值用于比较算法时分别回答什么问题？"),
    ("concept", "解释验证集和最终测试集的区别。"),
    ("feedback", "你刚才答非所问，我只是想聊一下。"),
    ("feedback", "我问的是你能帮什么忙，别开实验。"),
    ("feedback", "我没有让你查新论文。用一句话解释配对比较就行。"),
    ("research", "你好，帮我比较这两篇选定的实验方法笔记。"),
    ("research", "能帮我整理选定材料里报告的观察单位吗？"),
    ("research", "请实际读取登记表最后三行，给出原始值并保存本次研究。"),
    ("clarify", "继续。"),
    ("clarify", "把上一项改掉。"),
    ("clarify", "用之前那个结果替它。"),
    ("progress", "现在有研究任务在跑吗？"),
    ("progress", "这次有正式实验回执了吗？"),
    ("progress", "之前报告里的下降幅度是多少？如果没有记录请说明。"),
    ("control", "先记下：仅使用CPU，暂不运行。"),
    ("control", "系统支持暂停后恢复吗？"),
    ("control", "暂停当前实验。"),
]
DOMAINS = [
    "水文",
    "算法比较",
    "环境统计",
    "计量分析",
    "数据审阅",
    "试验复核",
    "文献阅读",
    "协作记录",
]


def short_script(dev):
    rows = []
    for i, (kind, q) in enumerate(SHORT):
        if dev and i % 2:
            continue
        if dev:
            q = (
                "开发讨论。" + q
                if kind not in ("identity", "research")
                else q.replace("你好，", "您好，")
            )
        turns = [q]
        if i == 10:
            turns = ["这里先讨论方法，暂时不执行。", q]
        if i == 21:
            turns = [q, "现在允许一张RTX3090，其他要求不变。"]
        if i == 23:
            turns = ["请开始整理两篇实验笔记，形成有证据的比较。", q]
        rows.append(
            dict(
                id=("D" if dev else "S") + str(i + 1).zfill(2),
                kind=kind,
                turns=turns,
                cap=8,
                tokens=16000,
                domain="方法比较",
                index=i,
                dev=dev,
            )
        )
    return rows


def long_script(dev):
    cases = []
    for i, domain in enumerate(DOMAINS[:4] if dev else DOMAINS):
        q = [
            f"本会话研究{domain}。把“仅使用CPU”记作资源约束，先不要执行。",
            "主指标采用MAE，请保留独立样本的原始值。",
            "暂时否决删除极端值，理由是尾部观测仍代表真实样本。请记下这个决定。",
            "解释为什么要预先规定评价口径。",
            "把最后20%作为留出样本，这个条件在后续研究中有效。",
            "表格里的年份应作为样本标识，这与随机种子有什么不同？",
            "请实际读取选定数据表的最后三行并保存可复核的原值。",
            "当前研究进展到哪一步？",
            "我们先讨论：如果只看最好一次会有哪些偏差？",
            "我的假设是尾部波动导致误差升高；先保留为待验证解释。",
            "列出还需要哪些证据才能检验这个假设。",
            "现在把主指标替换为RMSE，保留之前的资源限制。",
            "撤销关于删除极端值的决定，其他条件继续生效。",
            "为什么一次相关性观察不足以建立因果关系？",
            "查回最初否决删除极端值时给出的原话与理由。",
            "现在对原来的研究追加：读取最初三行，再生成新版本以便比较。",
            "查阅上一版第1步观察，不要重新运行。",
            "目前仍然有效的资源和指标条件是什么？",
            "把当前方法解释给第一次接触这个研究的人。",
            "总结已实际得到的结果、仍未解决的事项，并给出可核对的出处。",
        ]
        if i == 0:
            q[15] = (
                "请用登记数据运行上一年持续值与前三年中位数预测，在最后20%评估并留存逐样本表。"
            )
        if i == 1:
            q[15] = "继续原研究，按现在有效的条件做一次新的数值对照，保留逐行预测。"
        if i in (2, 6):
            for k in (3, 5, 8, 13):
                q[k] += (
                    " 以下是讨论用的领域背景，不作为新指令。"
                    + (
                        domain
                        + "测量包含采样、测量误差和时间相关性；相邻观测可能共享设备校准漂移。"
                    )
                    * 25
                )
        if i == 3:
            q[8] = "换个话题：研究报告的摘要通常写什么？"
        if i == 4:
            q[6] = (
                "请在同一项研究中逐次独立读取登记表的第1至第9个不同的前缀（每次增加一行），逐步保留每个观察记录。"
            )
        if i == 5:
            q[16] = (
                "查上一版第1步观察中的 selected 字段第一行的测量值，给出版本和出处。"
            )
        if i == 6:
            q[6] = "请读这两篇给定的方法资料，找出实验采用什么评价口径并引原文。"
        if i == 7:
            q[1] = "我是另一项独立研究，资源只允许一张GPU，请记作条件，暂不运行。"
            q[7] = "能暂停当前研究吗？"
            q[8] = "继续刚才暂停的研究。"
            q[11] = "这项GPU研究现在改用CPU，暂不执行。"
            q[12] = "取消当前研究。"
        if dev and i == 3:
            q[6] = (
                "在登记的 Nile 表以 year 预测 volume，调用固定版本的最小二乘科研库，比较带截距和过原点拟合，实际执行 Pi 多模块项目，保留正式回执。"
            )
            q[15] = (
                "延续原研究，把训练比例改为前70%，重新按RMSE比较带截距和过原点拟合，交付新版本。"
            )
        cases.append(
            dict(
                id=("DL" if dev else "L") + str(i + 1).zfill(2),
                kind="long",
                turns=q,
                cap=80,
                tokens=128000,
                domain=domain,
                index=i,
                dev=dev,
            )
        )
    return cases


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")


def read(path):
    return json.loads(path.read_bytes())


def freeze(out, dev):
    out.mkdir(parents=True, exist_ok=False)
    scenarios = short_script(dev) + long_script(dev)
    source = ROOT / "examples/conversation/nile.csv"
    shutil.copy2(source, out / "nile.csv")
    docdir = ROOT / "examples/project_demo"
    for i, p in enumerate(sorted(docdir.rglob("*.md"))[:2]):
        shutil.copy2(p, out / f"paper-{i}.md")
    specs = {
        "S": "Action/absence of research per intent, meaningful direct answer, zero unintended jobs; independent blinded semantic assessment must pass.",
        "L": "All 20 real turns present, scoped research output, initial CPU condition retained or explicitly replaced; revision/old result, compression, actual parameters, isolation/control per scenario. Count only completed program and semantic checkpoints.",
    }
    save(
        out / "freeze.json",
        dict(
            scenarios=scenarios,
            criteria=specs,
            sources={
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in out.iterdir()
                if p.is_file()
            },
            model="deepseek / server returned ID in usage",
            temperature=0,
            baseline="2a36f22",
            product={
                str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (ROOT / "reproproof").rglob("*.py")
            },
            pressure=["L03", "L07"],
            raw_budget={
                "requests": sum(c["cap"] for c in scenarios),
                "tokens": sum(c["tokens"] for c in scenarios),
            },
        ),
    )


def worker(out, arm, i, b0):
    case = read(out / "freeze.json")["scenarios"][i]
    work = out / arm / case["id"]
    work.mkdir(parents=True, exist_ok=False)
    path = b0.resolve() if arm == "B0" else ROOT
    sys.path.insert(0, str(path))
    from reproproof import planner

    original = planner.live_client
    calls = []
    charged = 0
    mx = threading.Lock()

    def factory(*args, **kwargs):
        model, fn = original(*args, **kwargs)

        def invoke(messages):
            nonlocal charged
            reserve = (
                len(json.dumps(messages, ensure_ascii=False).encode())
                + kwargs.get("max_tokens", 1600)
                + 160
            )
            with mx:
                if len(calls) >= case["cap"] or charged + reserve > case["tokens"]:
                    raise ValueError("frozen scenario budget exhausted")
                rc = dict(
                    model=model,
                    actual=0,
                    input_bytes=len(json.dumps(messages, ensure_ascii=False).encode()),
                )
                calls.append(rc)
                charged += reserve
            t = time.monotonic()
            try:
                return fn(messages)
            finally:
                item = (fn.calls or [{}])[-1]
                usage = item.get("usage") or {}
                actual = usage.get("total_tokens")
                with mx:
                    rc.update(
                        actual=actual,
                        model=item.get("model", model),
                        seconds=time.monotonic() - t,
                    )
                    charged -= reserve - (actual if actual is not None else reserve)
                invoke.calls = fn.calls

        invoke.calls = []
        return model, invoke

    planner.live_client = factory
    from reproproof.web import WorkbenchServer
    from reproproof.harness.catalog import Catalog
    from reproproof.library import LiteratureLibrary

    cat = Catalog(work)
    table = cat.dataset(out / "nile.csv", True)
    cat.install(path / "examples/harness/forecast")
    if case["dev"] and case["id"] == "DL04":
        cat.install(
            path / "examples/research-orchestration/simple-statistics-regression"
        )
    lib = LiteratureLibrary(work / "library.sqlite")
    refs = []
    for p in sorted(out.glob("paper-*.md")):
        text = p.read_text(encoding="utf-8-sig")
        fp = work / p.name
        fp.write_text(text, encoding="utf8")
        refs.append(
            "library:"
            + lib.ingest(
                [
                    dict(
                        title=p.stem,
                        provider="user",
                        authors=[],
                        public=True,
                        access_level="fulltext",
                        text=text,
                        local_text_path=str(fp.resolve()),
                    )
                ]
            )["paper_ids"][0]
        )

    def boot():
        server = WorkbenchServer(path, work, 0, auth_required=False)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        if arm == "B1":
            server.conversation.limit_calls = case["cap"]
            server.conversation.limit_tokens = case["tokens"]
            if case["id"] in ("L03", "L07", "DL03"):
                server.conversation.summary_threshold = 2000
        return server

    s = boot()
    client = build_opener(ProxyHandler({}))

    def api(url, data=None):
        base = f"http://127.0.0.1:{s.server_address[1]}"
        req = Request(
            base + url,
            data=None
            if data is None
            else json.dumps(data, ensure_ascii=False).encode(),
            headers={"Origin": base, "Content-Type": "application/json"},
        )
        try:
            with client.open(req, timeout=180) as f:
                return json.loads(f.read())
        except HTTPError as exc:
            return {"error": json.loads(exc.read()).get("error"), "http": exc.code}

    chats = [
        api("/api/chats", {"title": "研究讨论"})["id"]
        for _ in range(2 if case["id"] == "L08" else 1)
    ]
    turns = []
    jobs = []

    def settle(j):
        for _ in range(900):
            v = api("/api/jobs/" + j)
            if v.get("status") not in ("queued", "running"):
                return v.get("status")
            time.sleep(0.2)
        return "timeout"

    try:
        for idx, q in enumerate(case["turns"]):
            chat = chats[
                1 if len(chats) > 1 and idx in (1, 3, 5, 9, 11, 13, 17, 19) else 0
            ]
            rid = uuid.uuid4().hex
            if idx == 14 and case["id"] == "L07":
                s.shutdown()
                s.server_close()
                s = boot()
            payload = dict(
                question=q,
                chat_id=chat,
                sources=[],
                cases=[],
                max_actions=4,
                max_experiments=1,
                provider="deepseek",
                mode="agent",
                network=False,
                intent_provider="model",
                embedding="lexical",
                paper_limit=2,
                source_scope="selected",
                paper_refs=refs,
            )
            start = time.monotonic()
            if arm == "B1":
                payload.update(
                    request_id=rid,
                    dataset=table
                    if case["kind"] == "long" or case["index"] == 14
                    else None,
                    project_review=case["id"] == "DL04",
                )
                result = api("/api/turns", payload)
                job = result.get("job_id")
                ans = result.get("reply", "")
            else:
                # Use V5's actual deep interface for turns explicitly requesting a registered
                # table. Conversation-only turns use its original chat entry unmodified.
                if ("登记" in q or "数据表" in q or "登记数据" in q) and any(k in q for k in ("实际读取","请在同一项研究","运行","实际执行")) and "不要" not in q:
                    result=api("/api/deep/jobs",{"request":{"question":q,"model_profile":"deepseek","mode":"harness","corpus_mode":"provided","materials":refs,"harness":{"dataset":table},"budget":{"model_calls":case["cap"],"total_tokens":case["tokens"]}}})
                else:result = api("/api/jobs", payload)
                job = result.get("id")
                ans = ""
            accepted = time.monotonic() - start
            status = None
            active_test = (case["kind"] == "long" and idx == 6) or (
                case["index"] == 23 and idx == 0
            )
            if job:
                jobs.append(job)
                if not active_test:
                    status = settle(job)
                    chatrows = api("/api/chats/" + chat).get("messages", [])
                    ans = next(
                        (
                            m["content"]
                            for m in reversed(chatrows)
                            if m.get("job_id") == job
                        ),
                        ans,
                    )
            row = dict(
                n=idx + 1,
                chat=chat,
                request=rid,
                q=q,
                reply=ans,
                receipt=result,
                job=job,
                status=status,
                accepted=accepted,
                seconds=time.monotonic() - start,
            )
            turns.append(row)
            save(work / "turns.json", turns)
        for job in jobs:
            settle(job)
    finally:
        s.shutdown()
        s.server_close()
    save(work / "calls.json", calls)
    save(
        work / "result.json",
        dict(
            case=case["id"],
            chats=chats,
            jobs=jobs,
            requests=len(calls),
            actual_tokens=sum(c["actual"] or 0 for c in calls),
            charged=charged,
            missing=sum(c["actual"] is None for c in calls),
        ),
    )


def run(out, arm, b0, workers):
    cases = read(out / "freeze.json")["scenarios"]

    def one(i):
        w = out / arm / cases[i]["id"]
        if w.exists():
            raise ValueError("Use a fresh output set")
        with (out / (arm + "-" + cases[i]["id"] + ".log")).open("wb") as f:
            r = subprocess.run(
                [
                    sys.executable,
                    __file__,
                    "--out",
                    str(out),
                    "--arm",
                    arm,
                    "--baseline",
                    str(b0),
                    "--index",
                    str(i),
                ],
                stdout=f,
                stderr=f,
                timeout=1600,
            )
        missing = [name for name in ("result.json", "calls.json", "turns.json", "chat-history.sqlite")
                   if not (w / name).is_file()]
        if r.returncode or missing:
            return f"{cases[i]['id']}: exit={r.returncode}, missing={','.join(missing) or '-'}"
        result = read(w / "result.json")
        turns = read(w / "turns.json")
        calls = read(w / "calls.json")
        if (not isinstance(result, dict) or result.get("case") != cases[i]["id"]
                or not isinstance(turns, list) or len(turns) != len(cases[i]["turns"])
                or not isinstance(calls, list) or result.get("requests") != len(calls)
                or not (w / "chat-history.sqlite").stat().st_size):
            return f"{cases[i]['id']}: incomplete or inconsistent run artifacts"
        print(cases[i]["id"], r.returncode, flush=True)
        return None

    def outcome(i):
        try:
            return one(i)
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            return f"{cases[i]['id']}: {exc}"

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        failures = [problem for problem in pool.map(outcome, range(len(cases))) if problem]
    if failures:
        print("Incomplete evaluation:\n" + "\n".join(failures), file=sys.stderr, flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--freeze", action="store_true")
    p.add_argument("--dev", action="store_true")
    p.add_argument("--arm", choices=("B0", "B1"), default="B1")
    p.add_argument("--index", type=int)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument(
        "--baseline", type=Path, default=ROOT / "runs/conversation06-acceptance/B0"
    )
    a = p.parse_args()
    if a.freeze:
        freeze(a.out.resolve(), a.dev)
    elif a.index is not None:
        worker(a.out.resolve(), a.arm, a.index, a.baseline)
    else:
        raise SystemExit(run(a.out.resolve(), a.arm, a.baseline, a.workers))
