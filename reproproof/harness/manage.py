"""User-managed capability packages, skills and data on the loopback workbench."""

import json
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4

from .catalog import Catalog, SKILL, skill_metadata
from ..analyst.model import save


def saved_skill(root, sid, name, description):
    from ..analyst.service import get_research

    if not isinstance(name, str) or not SKILL.fullmatch(name) or len(name) > 64:
        raise ValueError("Use a lowercase hyphenated skill name")
    state = get_research(root, sid)
    h = state.get("harness") or {}
    if state["status"] != "completed" or not h.get("completed_tools"):
        raise ValueError("A completed tool-backed study is required")
    cat = Catalog(root)
    folder = cat.base / "drafts" / (name + "-" + uuid4().hex[:8])
    folder.mkdir(parents=True)
    tools = list(dict.fromkeys(h["completed_tools"]))
    text = description or state["request"]["question"]
    lines = [
        "---",
        "name: " + name,
        "description: " + json.dumps(text[:500], ensure_ascii=False),
        "metadata:",
        "  requires: " + json.dumps(tools),
        "---",
        "",
        "适用范围为同类数据与研究设计。重新读取输入列、单位与划分并核验独立结果。",
        "",
    ]
    directory = Path(state["report"]).parent / "experiment"
    for record in h["actions"]:
        if record["status"] != "observed":
            continue
        p = directory / record["folder"]
        protocol = json.loads((p / "protocol.json").read_bytes())
        args = protocol.get("arguments", {})
        lines.append(
            "- 使用 "
            + record["tool"]
            + "，以本次输入绑定参数 "
            + ", ".join(sorted(args))
            + "。"
        )
        if "expressions" in args:
            lines.append(
                "  复用经过运行的预测表达式，按本次字段重新绑定："
                + json.dumps(args["expressions"], ensure_ascii=False)
            )
        if (p / "predict.py").is_file():
            (folder / "scripts").mkdir(exist_ok=True)
            shutil.copy2(p / "predict.py", folder / "scripts" / (p.name + ".py"))
    lines.extend(
        [
            "",
            "保留对照、分母、逐样本表和验证回执。缺少所需工具、输入不同或对照不完整时重新设计。",
        ]
    )
    (folder / "SKILL.md").write_text("\n".join(lines), encoding="utf8")
    save(
        folder / "reproproof.plugin.json",
        dict(
            id="skill." + name,
            name=name,
            version="1.0.0",
            description=text[:500],
            schema_version=1,
            skills=["."],
        ),
    )
    return dict(id=cat.install(folder), draft=str(folder))


def wrap_script(cat, path, name, input_schema, output_schema, description, sample):
    # Contract for an already-reviewed local file with analyze(arguments, rows).
    from .catalog import PKG, plugin_process

    if (
        not PKG.fullmatch(name)
        or not Path(path).is_file()
        or Path(path).suffix != ".py"
    ):
        raise ValueError("Select a Python analysis script and valid package ID")
    folder = cat.base / "drafts" / (name + "-" + uuid4().hex[:8])
    folder.mkdir(parents=True)
    shutil.copyfile(path, folder / "analysis_script.py")
    (folder / "plugin.py").write_text(
        "import json\nfrom pathlib import Path\nfrom analysis_script import analyze\ndef register(ctx):\n    spec=json.loads(Path(__file__).with_name('tool.json').read_text(encoding='utf8'))\n    ctx.tool(handler=analyze, **spec)\n",
        encoding="utf8",
    )
    save(
        folder / "tool.json",
        dict(
            name="analyze",
            description=description,
            input_schema=input_schema,
            output_schema=output_schema,
        ),
    )
    save(
        folder / "reproproof.plugin.json",
        dict(
            id=name,
            name=name,
            description=description,
            version="1.0.0",
            schema_version=1,
            entry_point="plugin:register",
        ),
    )
    save(folder / "example.json", sample)
    with tempfile.TemporaryDirectory() as tmp:
        output = plugin_process(
            folder, dict(action="call", name="analyze", **sample), Path(tmp) / "test"
        )
    return dict(id=cat.install(folder), draft=str(folder), sample_result=output)


def manage(root, body):
    cat = Catalog(root)
    op = body.get("op", "list")
    if op == "install":
        return {"id": cat.install(body["path"])}
    if op == "enable":
        cat.enable(body["id"], body["enabled"] is True)
        return {"id": body["id"]}
    if op == "dataset":
        return {"id": cat.dataset(body["path"], body.get("public") is True)}
    if op == "save_skill":
        return saved_skill(
            root, body["session"], body["name"], body.get("description", "")
        )
    if op == "wrap":
        return wrap_script(
            cat,
            body["path"],
            body["name"],
            body["input_schema"],
            body["output_schema"],
            body["description"],
            body["sample"],
        )
    if op == "resume_task":
        from ..orchestration.recovery import resume
        return resume(root,body["session"],body["revision"],body["step"])
    if op == "pause":
        from ..analyst.service import _root

        p = _root(root, body["session"])
        if not p.is_dir():
            raise ValueError("Unknown research session")
        (p / "pause.request").touch()
        return {"status": "pause_requested"}
    if op == "describe" or op == "list":
        entries = cat.entries(body.get("servers", []))
        from .loop import CORE

        for k, (description, schema) in CORE.items():
            entries[k] = dict(
                kind="builtin", description=description, input_schema=schema
            )
        if op == "describe":
            s = entries[body["id"]]
            return {k: v for k, v in s.items() if k not in {"base", "path"}} | (
                {"instructions": skill_metadata(Path(s["path"]))[1]}
                if s["kind"] == "skill"
                else {}
            )
        return dict(
            packages=[
                {k: p[k] for k in ("id", "enabled", "manifest", "digest")}
                for p in cat.packages()
            ],
            datasets=cat.datasets(),
            entries=[
                dict(
                    id=k,
                    kind=v["kind"],
                    description=v["description"],
                    available=v.get("available",True),unavailable_reason=v.get("unavailable_reason"),executor=v.get("executor"),
                    missing=[r for r in v.get("requires", []) if r not in entries],
                )
                for k, v in entries.items()
            ],
        )
    raise ValueError("Unknown management action")
