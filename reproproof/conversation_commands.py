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
        if item["state_version"] != active["version"] and re.search(r"当前|目前|现在", question):
            paragraphs.append(f"历史版本 {label} 使用条件 v{item['state_version']}。"
                              f"当前 v{active['version']} 尚需复核。历史记录：{ref}")
            continue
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
    r"(?:请)?(?:先)?(?:查看|看一下|看看|查询|查)?(?:一下)?(?:当前|目前|现在)?"
    r"(?:这个|这项)?(?:研究|实验|任务)?(?:的)?(?:进度|进展)"
    r"(?:如何|怎么样|到哪(?:一?步|了)|到什么阶段)?"
)


# These grammars cover complete read-only clauses. Unrecognised wording belongs
# to the normal decision path, including requests that merely mention a query.
_QUERY_SEPARATOR = re.compile(
    r"\s*(?:[，,；;。！？?!、+＋\n]+\s*(?:(?:然后再|然后|接着|随后|顺便|最后|同时|并且|并|再)\s*)?"
    r"|然后|接着|随后|顺便|最后|并且|再(?=把|将|改|列|查|看|暂停|取消|恢复)|并(?=把|将|改|列|查|暂停|取消|恢复))\s*"
)
_QUERY_VERB = r"(?:请)?(?:先)?(?:列出|列|查看|看看|查询|查|显示|告诉我)?(?:一下)?"
_CONDITIONS = re.compile(
    _QUERY_VERB + r"(?:目前|当前|现在|如今)?的?(?:仍然|仍)?(?:有效|生效|适用)?的?"
    r"(?:(?:资源|指标|研究|实验)(?:和(?:指标|资源))?)?(?:约束|条件|限制|指标)"
    r"(?:有哪些|是什么|是什么内容|有哪[几些]项)?"
)
_RECALL = re.compile(
    r"(?:请)?(?:先)?(?:查回|找回|回忆|回查)(?:[^“”‘’「」『』\"'，,。；;！？?!\n]{0,120}?)"
    r"(?:原话(?:与理由|和理由)?|最初(?:的)?(?:原因|理由))"
)
_NUMBER = r"[0-9]+|[一二三四五六七八九]"
_OBSERVATION = re.compile(
    r"(?:请)?(?:先)?(?:查阅|查看|查询|回查|读取|查)?(?:上一版|上个版本|previous revision)\s*"
    rf"第\s*(?P<step>{_NUMBER})\s*步(?:的)?(?:实验)?(?:观察|结果|记录)?"
    r"(?:中的?\s*)?(?:(?P<field>[a-zA-Z][a-zA-Z0-9_./-]*)\s*字段\s*)?"
    rf"(?:第\s*(?P<row>{_NUMBER})\s*行(?:的)?(?:测量值|数值|值)?)?", re.I
)


def first_query(question):
    """Split off one complete ledger query; leave the remaining instruction intact."""
    clause, tail = split_clause(question)
    for name, grammar in (("status", STATUS_CLAUSE), ("conditions", _CONDITIONS),
                          ("recall", _RECALL), ("observation", _OBSERVATION)):
        if not grammar.fullmatch(clause):
            continue
        while tail:
            qualifier, rest = split_clause(tail)
            if name == "observation" and qualifier in {"不要重新运行", "不要重跑", "给出版本和出处", "给出出处"}:
                tail = rest
            elif name == "conditions" and qualifier in {"包括已撤销的条件", "列出已撤销的条件", "包括已撤销的约束"}:
                clause += "，" + qualifier
                tail = rest
            else:
                break
        return name, clause, tail
    return None


def split_clause(text):
    text = text.strip()
    match = _QUERY_SEPARATOR.search(text)
    if not match:
        return text, ""
    return text[:match.start()].strip(), text[match.end():].strip()


def metric_edit(question, items):
    match = re.fullmatch(r"(?:请)?(?:把|将)?主指标(?:改为|改成|换成|替换为)\s*([A-Za-z][A-Za-z0-9_-]*|平均绝对百分比误差|平均绝对误差|均方根误差|均方误差)[。.!！\s]*", question)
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


def exact_reply(c, t, name, q, before, tasks, target):
    """Return one query result. The caller decides when the turn is finished."""
    if name == "status":
        return c.status_result(t["chat"], tasks, target)
    if name == "observation":
        spec = _OBSERVATION.fullmatch(q)
        def number(value):
            return int(value) if value.isdigit() else "一二三四五六七八九".index(value) + 1
        read = dict(revision="previous", step=number(spec["step"]), field=spec["field"],
                    row=number(spec["row"]) if spec["row"] else None)
        value, why = c.lookup(tasks, {"target": target, "read": read})
        if why:
            return "clarify", why, {}
        reply = f"研究版本 {value['revision']} 第 {value['step']} 步"
        if read["row"]:
            reply += f"第 {read['row']} 行"
        reply += (
            "记录了 "
            + json.dumps(value["value"], ensure_ascii=False)
            + "。来源 "
            + value["artifact_ref"]
        )
        return "respond", reply, dict(evidence=value, state_version=before["version"])
    if name == "recall":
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
                return (
                    "respond",
                    "你当时说：“"
                    + hit["text"]
                    + "”。原消息 "
                    + hit["message_id"]
                    + ("。该条要求后来已变更。" if hit["historical"] else ""),
                    dict(message_ref=hit["message_id"]),
                )
        return "clarify", "没有找到可核对的原话，请给出原消息中的关键词。", {}
    if name == "conditions":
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
        defaults = [v["body"] for v in before["items"] if v["kind"]=="project_rule"]
        if defaults:
            reply = f"当前条件 v{before['version']}。项目默认：" + "；".join(defaults)
            if active:
                reply += "。本会话明确条件优先：" + "；".join(active)
            from .conversation_protocol import compile_conditions
            metric = compile_conditions(before)["fields"]["primary_metric"]
            if metric["parse_status"] == "resolved":
                reply += "。当前主指标：" + metric["value"]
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
        return "respond", reply, dict(state_version=before["version"])
    raise ValueError("Unknown ledger query")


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
