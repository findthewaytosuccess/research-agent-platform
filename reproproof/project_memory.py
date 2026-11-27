"""Project-wide instructions and a read-through index of source-backed conversation notes."""

import json
import re
import uuid

from .chat_store import _now
from .conversation_store import dump, excerpt, terms


def _private(alias):
    # Use the same conservative boundary as Conversation.profile, including older chats.
    return f"""(EXISTS (SELECT 1 FROM chat_privacy pv WHERE pv.chat_id={alias}.id)
        OR EXISTS (SELECT 1 FROM messages pm WHERE pm.chat_id={alias}.id AND
        (json_extract(pm.metadata_json,'$.result.private_input')=1 OR
         json_extract(pm.metadata_json,'$.result.provider')='local')))"""


def scope(db, chat):
    row = db.execute(
        "SELECT project_id FROM active_chats WHERE id=?", (chat,)
    ).fetchone()
    if not row or not row[0]:
        return None
    private = db.execute(
        "SELECT " + _private("c") + " FROM chats c WHERE c.id=?", (chat,)
    ).fetchone()[0]
    return {"project": row[0], "private": bool(private)}


def _key(group):
    return f"project-memory:{int(group['private'])}:{group['project']}"


def _config(db, group):
    row = db.execute(
        "SELECT value FROM chat_settings WHERE key=?", (_key(group),)
    ).fetchone()
    return (
        json.loads(row[0])
        if row
        else {"revision": 0, "auto": True, "rules": {}, "hidden": []}
    )


def _rules(db, group, config):
    if group["private"] or not config["rules"]:
        return config["rules"]
    # An origin can acquire private attachments after the rule was first saved.
    origins = sorted({v["chat"] for v in config["rules"].values()})
    marks = ",".join("?" for _ in origins)
    private = {
        r[0]
        for r in db.execute(
            f"SELECT c.id FROM chats c WHERE c.id IN ({marks}) AND " + _private("c"),
            origins,
        )
    }
    return {k: v for k, v in config["rules"].items() if v["chat"] not in private}


def rule_changes(db, chat):
    """Compare projected defaults by originating user message, not just similar text."""
    group = scope(db, chat)
    wanted = _rules(db, group, _config(db, group)) if group else {}
    old = {
        r["source"]: r["id"]
        for r in db.execute(
            "SELECT id,source FROM cm_item WHERE chat=? AND kind='project_rule' AND ended IS NULL",
            (chat,),
        )
    }
    active = {r["source"]: (title, r["text"]) for title, r in wanted.items()}
    return (
        [old[k] for k in old.keys() - active.keys()],
        [
            (source, title, text)
            for source, (title, text) in active.items()
            if source not in old
        ],
    )


def sync_rules(db, chat):
    """Freeze changed project defaults as normal versioned ledger items in this chat."""
    remove, add = rule_changes(db, chat)
    if not (remove or add):
        return
    db.execute("INSERT OR IGNORE INTO cm_head VALUES(?,0)", (chat,))
    db.execute("UPDATE cm_head SET version=version+1 WHERE chat=?", (chat,))
    version = db.execute(
        "SELECT version FROM cm_head WHERE chat=?", (chat,)
    ).fetchone()[0]
    for item in remove:
        db.execute(
            "UPDATE cm_item SET ended=?,ending='superseded' WHERE chat=? AND id=?",
            (version, chat, item),
        )
    for source, title, text in add:
        db.execute(
            "INSERT INTO cm_item VALUES(?,?,?,?,?,?,NULL,NULL,NULL)",
            (
                uuid.uuid4().hex,
                chat,
                "project_rule",
                title + "：" + text,
                source,
                version,
            ),
        )


def _notes(
    db,
    chat,
    group,
    config,
    *,
    query="",
    ref=None,
    limit=8,
    detail=False,
    neighbors_only=False,
):
    if not config["auto"]:
        return []
    # SQL scopes and searches the source rows before projecting a short index. No backfill
    # or copied excerpts are needed when a decision is corrected or a chat is moved.
    candidates = []
    topic = re.sub(
        r"(?:这个|本|同一|当前)?项目(?:记忆|里|中)?|(?:用户)?原话|来源(?:消息)?(?:编号)?|"
        r"请(?:查找|查|给出|回查)?|是什么|早先|登记的|给出",
        " ",
        query,
    )
    stop = {
        "the",
        "for",
        "this",
        "what",
        "was",
        "project",
        "memory",
        "please",
        "source",
        "from",
        "and",
    }
    wanted = sorted(
        terms(topic) - stop, key=lambda t: (-len(t), topic.casefold().find(t))
    )[:16]
    if query.strip() and not wanted:
        return []
    for kind, row_alias, table, body, source, stamp, extra in (
        (
            "decision",
            "i",
            "cm_item",
            "i.body",
            "i.source",
            "m.sequence",
            "i.kind IN ('decision','constraint') AND i.ended IS NULL",
        ),
        (
            "research",
            "t",
            "cm_task",
            "json_extract(t.config,'$.question')",
            "t.assistant_id",
            "m.sequence",
            "t.status IN ('completed','partial') AND t.revision IS NOT NULL AND "
            "EXISTS (SELECT 1 FROM cm_observation o WHERE o.task=t.id AND o.chat=t.chat AND o.revision=t.revision)",
        ),
    ):
        fields = (
            "i.kind AS entry_kind,i.born AS state_version"
            if kind == "decision"
            else "t.status AS entry_kind,t.state_version,t.sid,t.revision"
        )
        cond = [extra, "a.project_id=?", _private("a") + "=?"]
        params = [group["project"], int(group["private"])]
        if neighbors_only:
            cond.append("a.id<>?")
            params.append(chat)
        if ref:
            ids = [ref] if isinstance(ref, str) else ref
            cond.append(row_alias + ".id IN (" + ",".join("?" for _ in ids) + ")")
            params.extend(ids)

        if wanted:
            cond.append(
                "(" + " OR ".join(f"instr(lower({body}),?)>0" for _ in wanted) + ")"
            )
            params.extend(wanted)
        fields += ",m.created_at"
        rank = (
            "+".join(
                f"CASE WHEN instr(lower({body}),?)>0 THEN 1 ELSE 0 END" for _ in wanted
            )
            or "0"
        )
        preview = body if detail else f"substr({body},1,80)"
        query_sql = (
            f"SELECT {row_alias}.id,a.id AS chat,{source} AS source, {fields}, ({rank}) AS matches, "
            f"{preview} AS text FROM {table} {row_alias} JOIN active_chats a ON a.id={row_alias}.chat "
            f"JOIN messages m ON m.id={source} AND m.chat_id=a.id WHERE "
            + " AND ".join(cond)
            + f" ORDER BY matches DESC,{stamp} DESC LIMIT ? OFFSET ?"
        )
        skip = set(config["hidden"])
        offset = 0
        count = 0
        while count < limit:
            batch = db.execute(query_sql, (*wanted, *params, limit, offset)).fetchall()
            for r in batch:
                if r["id"] in skip:
                    continue
                entry = {**dict(r), "type": kind}
                candidates.append(entry)
                count += 1
                if count == limit:
                    break
            if len(batch) < limit:
                break
            offset += len(batch)

    def priority(entry):
        return (entry["matches"], entry["created_at"], entry["id"])

    return sorted(candidates, key=priority, reverse=True)[:limit]


def view(db, chat, *, query="", read=None):
    group = scope(db, chat)
    if not group:
        return None
    cfg = _config(db, group)
    rules = _rules(db, group, cfg)
    public_rules = {}
    visibility = {}
    for title, rule in rules.items():
        origin = rule["chat"]
        if origin not in visibility:
            visibility[origin] = scope(db, origin) == group
        public_rules[title] = {**rule, "source_visible": visibility[origin]}
    result = {
        **group,
        "revision": cfg["revision"],
        "auto": cfg["auto"],
        "rules": public_rules,
    }
    if read is not None:
        notes = _notes(db, chat, group, cfg, ref=read, limit=1, detail=True)
        if not notes:
            raise ValueError("该条项目记忆已失效、已隐藏或不在当前项目内。")
        item = notes[0]
        if item["type"] == "research":
            item["observations"] = [
                dict(r)
                for r in db.execute(
                    "SELECT step,ref FROM cm_observation WHERE chat=? AND task=? AND revision=? ORDER BY step LIMIT 12",
                    (item["chat"], item["id"], item["revision"]),
                )
            ]
        result["detail"] = item
    else:
        result["index"] = _notes(db, chat, group, cfg, query=query)
    return result


def model_context(db, chat, question):
    group = scope(db, chat)
    if not group:
        return None
    config = _config(db, group)
    index = _notes(db, chat, group, config, neighbors_only=True)
    selected = []
    if config["auto"] and question.strip():
        selected = _notes(
            db,
            chat,
            group,
            config,
            query=question,
            limit=3,
            detail=True,
            neighbors_only=True,
        )
        for entry in selected:
            entry["text"], entry["offset"] = excerpt(entry["text"] or "", question, 500)
    # Instructions are already frozen in active.items. Other chats' decisions
    # and observations are historical leads, never current experimental parameters.
    return {
        **group,
        "revision": config["revision"],
        "auto": config["auto"],
        "index": index,
        "recalled": selected,
    }


def dependencies(panel):
    if not panel:
        return None
    ids = sorted({row["id"] for k in ("recalled", "index") for row in panel.get(k, [])})
    if ids:
        return {k: panel[k] for k in ("project", "private", "revision")} | {"ids": ids}
    return None


def context_dependencies(db, chat, pack):
    """Carry provenance of earlier answers used to produce another answer."""
    panel = pack.get("project_memory")
    if not panel:
        return None
    base = dependencies(panel)
    ids = set(base["ids"] if base else ())
    messages = {
        entry[key]
        for section, key in (
            ("history", "id"),
            ("recall", "message_id"),
            ("published_research", "message"),
        )
        for entry in pack.get(section, [])
        if entry.get(key)
    }
    if messages:
        marks = ",".join("?" for _ in messages)
        rows = db.execute(
            f"SELECT metadata_json FROM messages WHERE chat_id=? AND id IN ({marks})",
            (chat, *messages),
        )
        for row in rows:
            result = json.loads(row[0]).get("result") or {}
            ids.update((result.get("project_memory_reads") or {}).get("ids", ()))
    if ids:
        return {k: panel[k] for k in ("project", "private", "revision")} | {
            "ids": sorted(ids)
        }
    return None


def dependency_filter(db, chat):
    """Check only references carried forward by previous answers in this chat."""
    from functools import lru_cache

    @lru_cache(maxsize=64)
    def eligible(project, private, revision, ids):
        group = scope(db, chat)
        if group != {"project": project, "private": private}:
            return False
        cfg = _config(db, group)
        if not cfg["auto"] or cfg["revision"] != revision:
            return False
        for start in range(0, len(ids), 128):
            batch = ids[start : start + 128]
            live = _notes(db, chat, group, cfg, ref=batch, limit=len(batch))
            if {row["id"] for row in live} != set(batch):
                return False
        return True

    def check(deps):
        return eligible(
            deps["project"], deps["private"], deps["revision"], tuple(deps["ids"])
        )

    return check


def parse_command(question):
    """Only complete explicit memory commands may update shared project instructions."""
    text = question.strip()
    natural = re.fullmatch(
        r"(?:请)?(?:记住|更新)?(?:本|这个|当前)?项目约定[：:]\s*(.+)", text, re.S
    )
    if natural:
        text = "/memory set " + natural[1]
    named = re.fullmatch(
        r"(?:请)?(?:把|将)?(?:以后)?(?:这个|本|当前)项目(?:以后)?的?(主指标|训练比例|报告语言)"
        r"(?:以后)?(?:都)?(?:改为|改成|改用|采用|使用|用)\s*([^，,。；;！？?\n]+)[。！!]*",
        text,
    )
    if named:
        text = "/memory set " + named[1] + " = " + named[2]
    if text in {"项目记忆", "查看项目记忆", "查看项目约定"}:
        text = "/memory"
    if not re.match(r"^/memory(?:\s|$)", text):
        return None
    cmd = text[len("/memory") :].strip()
    if not cmd:
        return ("list", "")
    op, _, arg = cmd.partition(" ")
    return op, arg.strip()


def bind_read(question, decision, panel):
    """Resolve a request for the original wording against visible decision records."""
    if (
        not panel
        or decision.get("action") not in {"respond", "read"}
        or decision.get("changes")
    ):
        return
    if re.search(
        r"暂停|恢复|取消|改为|改用|运行实验|执行实验|然后|随后|接着", question
    ):
        return
    selector = decision.get("read") or {}
    if not isinstance(selector, dict):
        selector = {}
    requested = re.search(
        r"(?:项目记忆|project memory)(?:条目)?\s*(?:编号|ID|#)?\s*([0-9a-f]{32})\b",
        question,
        re.I | re.ASCII,
    )
    if requested and re.search(r"回查|查阅|读取|查原话|read|look up", question, re.I):
        field = re.search(r"(?:字段|field)\s*[`‘“]?([A-Za-z0-9_./-]+)", question, re.I)
        step = re.search(r"第\s*(\d+)\s*步|step\s*(\d+)", question, re.I)
        if field:
            selector = {**selector, "field": field[1]}
        if step:
            selector = {**selector, "step": int(step[1] or step[2])}
        decision.update(
            action="read", read={**selector, "project_memory_id": requested[1].lower()}
        )
        return
    if selector.get("project_memory_id"):
        return
    if not (
        re.search(
            r"项目记忆|项目.{0,12}(?:早先|之前|以前)|其他对话|project memory",
            question,
            re.I,
        )
        and re.search(r"原话|出处|来源|original wording|source", question, re.I)
    ):
        return
    notes = panel["recalled"]
    selected = next(
        (
            row
            for row in notes
            if row["id"] == decision.get("target")
            or row["source"] == selector.get("message_id")
        ),
        None,
    )
    if selected is None and len(notes) == 1:
        selected = notes[0]
    if selected and selected["type"] == "decision":
        decision.update(action="read", read={"project_memory_id": selected["id"]})
    elif decision.get("action") == "respond" and not selected:
        decision.update(
            action="clarify", reply="请指定要回查的项目记忆主题或条目编号。"
        )


def read_for_turn(memory, chat, ref, selector, workspace, question=""):
    """Resolve a note in the destination's current scope, then read its pinned observation."""
    from .conversation_evidence import read_result

    if selector.get("field") is not None and not isinstance(selector["field"], str):
        raise ValueError("请指定登记的字段路径或表名。")
    if not isinstance(ref, str) or not re.fullmatch("[a-f0-9]{32}", ref):
        raise ValueError("项目记忆编号无效。")
    with memory.db() as db:
        db.execute("BEGIN")
        panel = view(db, chat, read=ref)
        if not panel:
            raise ValueError("当前对话未加入研究项目。")
        item = panel["detail"]
        receipt = dict(
            project_memory_id=ref,
            source_chat=item["chat"],
            source_message=item["source"],
            state_version=item["state_version"],
            type=item["type"],
        )
        text, offset = excerpt(item["text"], question, 2000)
        if len(text) < len(item["text"]):
            receipt["excerpt_offset"] = offset
            text = "原文节选：" + text
        if item["type"] != "research" and any(
            selector.get(k) is not None for k in ("step", "row", "field")
        ):
            raise ValueError("该条目记录的是用户决定。请选取有已登记观察的研究回执。")
        if item["type"] == "research":
            if selector.get("revision") not in (
                None,
                "",
                "previous",
                "current",
                item["revision"],
            ):
                raise ValueError("指定研究版本与项目记忆的冻结版本不一致。")
            receipt.update(session=item["sid"], revision=item["revision"])
            step = selector.get("step")
            if step is None and (
                selector.get("field") is not None or selector.get("row") is not None
            ):
                if len(item["observations"]) != 1:
                    raise ValueError("请指定要回读的研究步骤。")
                step = item["observations"][0]["step"]
            if step is not None:
                if type(step) is not int or step < 1:
                    raise ValueError("请指定登记的实验步骤。")
                bound = db.execute(
                    "SELECT ref FROM cm_observation WHERE chat=? AND task=? AND revision=? AND step=?",
                    (item["chat"], ref, item["revision"], step),
                ).fetchone()
                if not bound:
                    raise ValueError("该版本没有登记这一步观察。")
                value = read_result(
                    workspace,
                    item["sid"],
                    item["revision"],
                    step,
                    selector.get("field"),
                    selector.get("row"),
                )
                if value["artifact_ref"] != bound[0]:
                    raise ValueError("工件引用与登记版本不符。")
                receipt.update(value)
                text = dump(value["value"])
            else:
                text += "\n" + " ".join(o["ref"] for o in item["observations"])
        marker = {k: panel[k] for k in ("project", "private", "revision")} | {
            "ids": [ref]
        }
    link = f"/?chat={item['chat']}#message-{item['source']}"
    reply = f"项目记录（条件 v{item['state_version']}）：{text}\n[来源消息 {item['source']}]({link})"
    if receipt.get("revision"):
        url = f"/deep-research?session={receipt['session']}&revision={receipt['revision']}&chat={item['chat']}"
        reply += f"\n[打开冻结的研究版本]({url})"
        if receipt.get("artifact_ref"):
            reply += f" · 工件 {receipt['artifact_ref']}"
    return reply, receipt, marker


def command(memory, chat, mid, original, command, expected=None):
    op, arg = command
    with memory.db(True) as db:
        panel = view(db, chat)
        if not panel:
            return "请先将这段对话放入研究项目，再使用项目记忆。", {}
        cfg = _config(db, panel)
        if op in {"set", "unset", "forget", "auto"}:
            if expected and any(
                panel[k] != expected.get(k) for k in ("project", "private", "revision")
            ):
                raise ValueError("项目记忆已变化，请刷新后再修改。")
            message = db.execute(
                "SELECT content FROM messages WHERE id=? AND chat_id=? AND role='user'",
                (mid, chat),
            ).fetchone()
            if not message or message[0] != original:
                raise ValueError("项目约定需要当前用户消息作为来源。")
            if op == "set":
                match = re.fullmatch(r"([^=＝\n]{1,80})[=＝](.{1,1800})", arg, re.S)
                if not match or not all(v.strip() for v in match.groups()):
                    raise ValueError("请使用 /memory set 名称 = 约定内容")
                title, text = (v.strip() for v in match.groups())
                cfg["rules"][title] = dict(
                    text=text, source=mid, chat=chat, updated_at=_now()
                )
                reply = f"已保存项目约定“{title}”。"
            elif op == "unset":
                if arg not in panel["rules"]:
                    raise ValueError("没有找到这项项目约定。")
                del cfg["rules"][arg]
                reply = f"已撤销项目约定“{arg}”。"
            elif op == "auto" and arg in {"on", "off"}:
                cfg["auto"] = arg == "on"
                reply = (
                    "已开启项目自动记忆。" if cfg["auto"] else "已关闭项目自动记忆。"
                )
            elif op == "forget" and re.fullmatch("[a-f0-9]{32}", arg):
                item = view(db, chat, read=arg)["detail"]
                cfg["hidden"].append(item["id"])
                reply = "已从项目自动记忆中隐藏该条目，原对话可回查。"
            else:
                raise ValueError(
                    "请使用 /memory auto on、/memory auto off 或 /memory forget 条目ID"
                )
            cfg["revision"] += 1
            db.execute(
                "INSERT OR REPLACE INTO chat_settings VALUES(?,?)",
                (_key(panel), dump(cfg)),
            )
            if op in {"set", "unset"}:
                sync_rules(db, chat)
            return reply, dict(project=panel["project"], revision=cfg["revision"])
        if op == "read" and re.fullmatch("[a-f0-9]{32}", arg):
            item = view(db, chat, read=arg)["detail"]
            refs = " ".join(o["ref"] for o in item.get("observations", []))
            return (
                f"项目历史记录（条件 v{item['state_version']}）\n{item['text']}\n"
                f"来源消息 {item['source']}" + ("\n工件 " + refs if refs else "")
            ), {"detail": item}
        if op == "find" and arg:
            panel = view(db, chat, query=arg)
        elif op != "list" or arg:
            raise ValueError(
                "可用 /memory、/memory find 关键词、/memory read 条目ID 管理项目记忆。"
            )
        lines = [
            "项目约定",
            *(f"- {k}：{v['text']}" for k, v in panel["rules"].items()),
        ]
        lines.extend(
            [
                "",
                "项目自动记忆" if panel["auto"] else "项目自动记忆已关闭",
                *(f"- {v['text']} · {v['id']}" for v in panel["index"]),
            ]
        )
        return "\n".join(lines), {
            "project": panel["project"],
            "revision": panel["revision"],
        }
