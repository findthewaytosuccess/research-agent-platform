"""Resolve only the indicated session/revision and accepted observation in that scope."""

import csv
import json
from pathlib import Path
import re
from .research_runtime.store import Registry


def read_result(root, sid, revision, step, field=None, row=None, offset=None, limit=60):
    if (
        not re.fullmatch("[0-9a-f]{32}", sid)
        or not re.fullmatch("rev-[0-9a-f]{12}", revision)
        or type(step) != int
        or not 1 <= step <= 999
    ):
        raise ValueError("无效的研究版本或步骤")
    parent = Path(root).resolve() / "deep-research" / sid
    base = parent / revision
    state = json.loads((base / "research_summary.json").read_bytes())
    if state["session_id"] != sid or state["revision"] != revision:
        raise ValueError("研究版本身份不符")
    rec = next(
        (
            r
            for r in state.get("harness", {}).get("actions", [])
            if r.get("folder") == f"step-{step:02d}"
        ),
        None,
    )
    if not rec:
        raise ValueError("该版本没有这一步")
    if rec["status"] != "observed":
        if field not in ("reason", "arguments"):
            raise ValueError("该步未取得已核验的观察")
        value = rec.get(field)
        ref = state["session_ref"]
    else:
        reg = Registry(parent / "registry", "analyst-" + sid)
        ref = rec["ref"]
        with reg.db() as db:
            value = json.loads(reg.read(db, ref))
        if field and field.endswith(".csv"):
            entry = rec.get("files", {}).get(field)
            if not entry or Path(field).name != field:
                raise ValueError("该步骤未登记此数据表")
            p = base / "experiment" / rec["folder"] / field
            import hashlib, io

            raw = p.read_bytes()
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise ValueError("数据表指纹已变化")
            if type(row) != int:
                raise ValueError("请指定数据行（从1开始）")
            value = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
        elif field:
            for key in field.strip("/").split("/"):
                value = (
                    value[int(key)]
                    if isinstance(value, list) and key.isdigit()
                    else value[key]
                )
    if row is not None:
        if (
            not isinstance(value, list)
            or type(row) != int
            or not 1 <= row <= len(value)
        ):
            raise ValueError("数据行不存在")
        value = value[row - 1]
    if offset is not None:
        if (
            type(offset) != int
            or offset < 0
            or not isinstance(value, list)
            or not 1 <= limit <= 100
        ):
            raise ValueError("无效分页")
        value = value[offset : offset + limit]
    if len(json.dumps(value, ensure_ascii=False)) > 12000:
        raise ValueError("结果较长，请选择字段或行")
    return dict(
        session=sid,
        revision=revision,
        step=step,
        field=field,
        row=row,
        artifact_ref=ref,
        value=value,
    )
