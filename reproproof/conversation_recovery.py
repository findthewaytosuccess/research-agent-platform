"""Reconcile worker and chat records after an owning process exits."""

import os
import json
from pathlib import Path


def alive(pid):
    if not pid:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        handle = k.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            code = ctypes.c_ulong()
            return (
                not k.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
                or code.value == 259
            )
        finally:
            k.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except ProcessLookupError:
        return False


def checkpoint(c, task):
    folder = c.server.out / "deep-research" / task["sid"]
    records = []
    for path in folder.glob("rev-*/experiment/step-*/task-context.json"):
        ctx = json.loads(path.read_bytes())
        if (
            ctx.get("session") == task["sid"]
            and not (path.parent / "task-result.json").exists()
        ):
            records.append((path.parent.parent.parent.name, path.parent.name))
    with c.mem.db() as db:
        job=db.execute("SELECT request FROM cm_task WHERE id=? AND sid=?",(task["id"],task["sid"])).fetchone()
    if not job:return None
    accepted=[]
    for p in folder.glob("rev-*/harness-checkpoint.json"):
        cp=json.loads(p.read_bytes())
        if cp["state"]["request"].get("conversation_state",{}).get("request_id")==job[0] and not (p.parent/"research_summary.json").exists() and not (p.parent/"experiment"/f"step-{cp['next_step']:02d}").exists():
            accepted.append((p.parent.name,"harness"))
    if len(accepted)==1:return accepted[0]
    records=[r for r in records if json.loads((folder/r[0]/"experiment"/r[1]/"task-context.json").read_bytes()).get("research_state",{}).get("request_id")==job[0]]
    if len(records) != 1:
        return None
    return records[0]


def recover(c):
    mem = c.mem
    s = c.server
    updates = []
    with mem.db(True) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS cm_owner(id TEXT PRIMARY KEY,pid INTEGER)"
        )
        for r in list(
            db.execute(
                "SELECT t.*,o.pid FROM cm_task t LEFT JOIN cm_owner o ON o.id=t.id WHERE status IN ('queued','running','paused','pause_requested','cancel_requested')"
            )
        ):
            if alive(r["pid"]):
                continue
            folder = s.out / "deep-research" / r["sid"]
            state = None
            try:
                rev = json.loads((folder / "latest.json").read_bytes())["revision"]
                st = json.loads((folder / rev / "research_summary.json").read_bytes())
                expected = json.loads(r["config"]).get("snapshot", {})
                if expected and st["request"].get("conversation_state") == expected:
                    state = st
            except (OSError, ValueError, KeyError):
                pass
            if state:
                answer = state["findings"].get("answer") or "已恢复登记的研究结果。"
                status = "completed" if state["status"] == "completed" else "partial"
                db.execute(
                    "UPDATE cm_task SET status=?,revision=?,progress=? WHERE id=?",
                    (status, state["revision"], answer[:350], r["id"]),
                )
                updates.append(
                    (
                        r["chat"],
                        r["assistant_id"],
                        answer,
                        {
                            "status": "completed",
                            "result": {
                                "session_id": r["sid"],
                                "revision": state["revision"],
                                "state_version": r["state_version"],
                            },
                        },
                    )
                )
            else:
                msg = "服务已重启，聊天和研究条件均已保存；执行尚未恢复。"
                db.execute(
                    "UPDATE cm_task SET status='interrupted',progress=? WHERE id=?",
                    (msg, r["id"]),
                )
                updates.append(
                    (r["chat"], r["assistant_id"], msg, {"status": "failed"})
                )
        for r in list(
            db.execute(
                "SELECT t.chat,t.request,t.assistant_id,o.pid FROM cm_turn t LEFT JOIN cm_owner o ON o.id=t.assistant_id WHERE t.status='deciding'"
            )
        ):
            if not alive(r["pid"]):
                db.execute(
                    "UPDATE cm_turn SET status='interrupted' WHERE chat=? AND request=?",
                    (r["chat"], r["request"]),
                )
                updates.append(
                    (
                        r["chat"],
                        r["assistant_id"],
                        "服务已重启，上一条消息仍可查阅。",
                        {"status": "failed"},
                    )
                )
    for cid, mid, answer, metadata in updates:
        s.chat_store.set_message(mid, answer, chat_id=cid, **metadata)
