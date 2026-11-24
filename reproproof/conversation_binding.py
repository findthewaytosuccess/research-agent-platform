"""Explicit deep-workbench to chat binding, preserving ownership and prior versions."""

import time, uuid
from .analyst import service
from .analyst.literature_view import chat_answer
from .conversation_store import dump


def bind(c, sid, chat):
    s = c.server
    st = service.get_research(s.out, sid)
    with c.dispatch:
        with c.mem.db() as db:
            prior = db.execute(
                "SELECT chat,id FROM cm_task WHERE sid=? ORDER BY rowid DESC LIMIT 1",
                (sid,),
            ).fetchone()
        if prior:
            if not s.chat_store.exists(prior[0]):
                raise ValueError("该研究所属对话已移入回收站，请先恢复。")
            if chat and prior[0] != chat:
                raise ValueError("研究已关联其他会话")
            return prior
        if chat:
            if not s.chat_store.get(chat):
                raise ValueError("会话不存在")
        else:
            chat = s.chat_store.create(st["request"]["question"][:64])["id"]
        if st["request"]["model_profile"] == "local":
            s.mark_private_chat(chat)
        jid = uuid.uuid4().hex
        mid = s.chat_store.append(
            chat,
            "assistant",
            chat_answer(st),
            job_id=jid,
            result=dict(
                session_id=sid,
                revision=st["revision"],
                provider=st["request"]["model_profile"],
                literature_view=1,
            ),
        )["id"]
        version = c.mem.state(chat)["version"]
        with c.mem.db(True) as db:
            db.execute("INSERT OR IGNORE INTO cm_head VALUES(?,0)", (chat,))
            db.execute(
                "INSERT INTO cm_task VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    jid,
                    chat,
                    sid,
                    version,
                    "completed" if st["status"] == "completed" else "partial",
                    "已关联研究版本",
                    st["revision"],
                    None,
                    mid,
                    dump({"legacy": False}),
                    time.time(),
                ),
            )
        return chat, jid


def submit(c, body):
    sid = body.get("session")
    chat = body.get("chat_id")
    target = None
    if sid:
        chat, target = bind(c, sid, chat)
    elif not chat or not c.server.chat_store.get(chat):
        raise ValueError("请选择会话")
    if body.get("bind_only"):
        return dict(chat_id=chat)
    if sid:
        prior = service.get_research(c.server.out, sid)["request"]
        base = {
            **prior,
            "question": body["instruction"],
            "materials": list(
                dict.fromkeys(prior["materials"] + body.get("material", []))
            ),
        }
    else:
        base = dict(body["request"])
    if not sid and ("pilot_dataset" in base or "conversation_state" in base):
        raise ValueError("只能选择已登记资料")
    for k in ("scope", "budget", "mode"):
        if k in body:
            base[k] = body[k]
    req = service.request(service.configured(base, c.server.out))
    if any(not m.startswith("library:") for m in req["materials"]):
        raise ValueError("网页仅支持文库资料")
    service._sources(req, c.server.out)
    if req["model_profile"] == "local":
        c.server.mark_private_chat(chat)
    question=req["question"];changes=[]
    if not sid:
        if len(question)<=2000:changes.append(dict(op="add",kind="goal",quote=question))
        for value in req["constraints"].values():
            if isinstance(value,str) and value.strip() and len(value)<=2000:
                question+="\n"+value;changes.append(dict(op="add",kind="constraint",quote=value))
    result = c.turn(
        dict(
            chat_id=chat,
            request_id=body["request_id"],
            question=question,_study_changes=changes,
            provider=req["model_profile"],
            paper_refs=req["materials"],
            dataset=req.get("harness", {}).get("dataset"),
            target=target,
            _explicit_study=req,
            selected_hypothesis=body.get("selected"),
        )
    )
    if not result.get("job_id"):
        raise ValueError(result.get("reply") or "研究任务未提交")
    return dict(
        id=result["job_id"],
        session_id=result["research_session_id"],
        chat_id=chat,
        status="queued",
    )
