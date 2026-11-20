"""Handle exact requests that can be answered from the current conversation ledger."""

import json
import re
from .conversation_store import terms
from .conversation_protocol import table_slice


def compute_resource_edit(text, items):
    """Bind an unqualified, explicit compute-device switch to one active resource."""
    if re.search(r"[?？]|如果|假如|能否|是否|不要改|不改|可能|考虑|建议|或者|或是", text):
        return None
    change = re.fullmatch(
        r"(?:请)?(?:把|将)?(?:这项|该|当前|本次|这个|后续)?"
        r"(?:(?:CPU|GPU|TPU)\s*)?(?:研究|实验|计算|运行|资源|设备)?"
        r"(?:条件|配置)?(?:现在|以后|后续)?\s*"
        r"(?P<quote>(?:改用|改为|切换到|换成)\s*(?:仅|只)?(?:使用)?\s*(?:CPU|GPU|TPU))"
        r"\s*(?:[，,。；;]\s*(?:暂不|先不|不要)(?:执行|运行))?[。！!\s]*", text.strip(), re.I,
    )
    if not change:
        return None
    candidates = [item for item in items if item["kind"] in ("constraint", "decision")
                  and re.search(r"CPU|GPU|TPU", item["body"], re.I)]
    if len(candidates) != 1:
        return None
    target = candidates[0]
    if re.search(r"[，,；;]|并且|同时|内存|显存|时长|预算|存储|GB|小时", target["body"], re.I):
        return None
    return dict(op="replace", target=target["id"], kind=target["kind"], quote=change["quote"])


def observation_query(text):
    if not re.search(r"上一版|上个版本|previous revision", text, re.I):
        return None
    step = re.search(r"第\s*([0-9]+|[一二三四五六七八九])\s*步", text)
    if not step:
        return None

    def integer(v):
        return int(v) if v.isdigit() else "一二三四五六七八九".index(v) + 1

    row = re.search(r"第\s*([0-9]+|[一二三四五六七八九])\s*行", text)
    field = re.search(r"([\w./-]*[a-zA-Z][a-zA-Z0-9_./-]*)\s*字段", text, re.ASCII)
    return dict(
        revision="previous",
        step=integer(step[1]),
        row=integer(row[1]) if row else None,
        field=field[1] if field else None,
    )


def recorded_answer(c, turn, question):
    """When synthesis has no quota, deliver recorded findings for a read-only recap."""
    if not re.search(r"总结|汇总|回顾|解释.{0,8}(?:当前|本次|这个)(?:研究|方法)|(?:当前|本次)方法.{0,6}解释|recap|summari[sz]e", question, re.I):
        return None
    if re.search(r"运行|执行|暂停|取消|恢复|启动|改为|换成|删除|生成|检索|上传|比较一下|再.{0,5}(?:计算|预测)|\b(?:run|rerun|re-run|cancel|pause|resume|start|change|update)\b", question, re.I):
        return None
    chat = turn["chat"]
    deliveries = c.mem.recent_deliveries(chat)
    if not deliveries:
        return None
    active = c.mem.state(chat)
    paragraphs = []
    gaps = [x["body"] for x in active["items"] if x["kind"] in ("open_item", "hypothesis")]
    sources = []
    for item in deliveries:
        with c.mem.db() as db:
            task = db.execute("SELECT sid,config FROM cm_task WHERE chat=? AND id=?", (chat, item["run"])).fetchone()
            obs = db.execute("SELECT ref FROM cm_observation WHERE chat=? AND task=? ORDER BY step DESC LIMIT 1",
                             (chat, item["run"])).fetchone()
        revision = item["revision"]
        if not task:
            continue
        label = revision or item["run"]
        ref = obs[0] if obs else item["message"]
        sources.append(ref)
        goal = str(json.loads(task["config"]).get("question", ""))[:140]
        paragraphs.append(f"研究目标：{goal}\n已交付（条件 v{item['state_version']}，版本 {label}）："
                          f"{item['answer']}\n来源：{ref}")
        if revision and re.fullmatch(r"rev-[a-f0-9]{12}", revision) and re.fullmatch(r"[a-f0-9]{32}", task["sid"]):
            path = c.server.out / "deep-research" / task["sid"] / revision / "findings.json"
            try:
                finding = json.loads(path.read_bytes())
            except (OSError, ValueError):
                continue
            if isinstance(finding, dict):
                gaps.extend(row["text"] for row in finding.get("gaps") or []
                            if isinstance(row, dict) and isinstance(row.get("text"), str))
    if not paragraphs:
        return None
    unresolved = "；".join(dict.fromkeys(gaps))[:1000] if gaps else "当前记录未列出待解决事项。"
    text = f"本轮模型额度不足，以下摘自本会话已交付的研究记录。待核对：{unresolved}\n\n" + "\n\n".join(paragraphs)
    return c.finish(turn, "respond", text, dict(response_source="stored_research", sources=sources,
                                                state_version=active["version"]))


STATUS_CLAUSE = re.compile(
    r"(?:请)?(?:先)?(?:查看|看一下|看看|查询)?(?:一下)?(?:当前|目前|现在)?"
    r"(?:这个|这项)?(?:研究|实验|任务)?(?:的)?(?:进度|进展)"
    r"(?:如何|怎么样|到哪(?:一?步|了)|到什么阶段)?"
)


def status_tail(question):
    """Return the rest of a leading status request, or None for general routing."""
    match = STATUS_CLAUSE.match(question.strip())
    if not match:
        return None
    rest = question.strip()[match.end():].strip()
    if not rest.strip("？?。！! "):
        return ""
    separator = re.match(r"(?:[，,；;？?。]\s*(?:然后|再|顺便|并且|并)?|然后|再|顺便|并且)\s*", rest)
    return rest[separator.end():].strip() if separator else None


def metric_edit(question, items):
    match = re.fullmatch(r"(?:请)?(?:把|将)?主指标(?:改为|改成|换成|替换为)\s*([A-Za-z][A-Za-z0-9_-]*)[。.!！\s]*", question)
    if not match:
        return None
    candidates = [v for v in items if v["kind"] in {"decision","constraint"} and "主指标" in v["body"]]
    if len(candidates) > 1 or any(re.search(r"[，,；;]|并|同时|且|以及|另外", v["body"]) for v in candidates):
        return None
    quote = question.rstrip("。.!！ ")
    if candidates:
        old = candidates[0]
        return dict(op="replace", kind=old["kind"], target=old["id"], quote=quote)
    return dict(op="add", kind="decision", quote=quote)


def exact_reply(c, t, q, before, tasks):
    read = observation_query(q)
    if read:
        value, why = c.lookup(tasks, {"read": read})
        if why:
            return c.finish(t, "clarify", why, {})
        reply = f"研究版本 {value['revision']} 第 {value['step']} 步"
        if read["row"]:
            reply += f"第 {read['row']} 行"
        reply += (
            "记录了 "
            + json.dumps(value["value"], ensure_ascii=False)
            + "。来源 "
            + value["artifact_ref"]
        )
        return c.finish(
            t, "respond", reply, dict(evidence=value, state_version=before["version"])
        )
    if re.search(r"查回|找回|回忆|回查", q) and re.search(
        r"原话|最初.{0,20}(?:原因|理由)", q
    ):
        candidates = c.mem.recall(t["chat"], q, 20)
        candidates = [
            r
            for r in candidates
            if r["role"] == "user"
            and r["message_id"] != t["user_id"]
            and not re.search("查回|找回|回查", r["text"])
        ]
        if candidates:
            hit = max(candidates, key=lambda r: len(terms(q) & terms(r["text"])))
            if len(terms(q) & terms(hit["text"])) >= 2:
                return c.finish(
                    t,
                    "respond",
                    "你当时说：“"
                    + hit["text"]
                    + "”。原消息 "
                    + hit["message_id"]
                    + ("。该条要求后来已变更。" if hit["historical"] else ""),
                    dict(message_ref=hit["message_id"]),
                )
    if re.search(r"(?:目前|当前|如今).{0,14}(?:有效|适用).{0,15}(?:条件|指标|约束)", q):
        active = [
            v["body"]
            for v in before["items"]
            if v["kind"] in {"constraint", "goal", "decision"}
        ]
        reply = (
            "当前条件 v"
            + str(before["version"])
            + "："
            + ("；".join(active) or "尚未登记约束")
        )
        if re.search("撤销|取消", q):
            with c.mem.db() as db:
                gone = [
                    r[0]
                    for r in db.execute(
                        "SELECT body FROM cm_item WHERE chat=? AND ending='retracted' ORDER BY ended",
                        (t["chat"],),
                    )
                ]
            reply += "。已撤销：" + ("；".join(gone) or "无")
        return c.finish(t, "respond", reply, dict(state_version=before["version"]))
    return None


def requested_reads(question, columns):
    """Resolve explicit first/last slices or a monotone prefix sweep on a registered table."""
    if not re.search(r"读取|读出|查看|提取|取出", question) or re.search(
        r"不要.{0,8}(?:读取|执行)|拟合|训练|预测|绘图|画图|如何|为什么", question
    ):
        return []
    if len(columns) > 8 or re.search(
        r"仅.{0,6}列|只.{0,6}列|筛选|过滤|排序|降序|升序", question
    ):
        return []
    prefix = re.search(
        r"第?\s*(\d+)\s*(?:至|到|[-–])\s*第?\s*(\d+)\s*个.{0,6}前缀", question
    )
    if prefix:
        start, stop = map(int, prefix.groups())
        if 1 <= start <= stop <= 60:
            return [
                dict(end="first", count=n, columns=columns)
                for n in range(start, stop + 1)
            ]
    selection = table_slice(question)
    return [dict(**selection, columns=columns)] if selection else []
