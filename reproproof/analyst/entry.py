"""CLI and loopback workbench adapters for the shared research service."""

import json
from pathlib import Path


def arguments(commands):
    start = commands.add_parser("research-deep", help="模型驱动的深度研究与检索对照实验")
    start.add_argument("--request", type=Path)
    start.add_argument("--question")
    start.add_argument("--model-profile", choices=("local", "deepseek"))
    start.add_argument("--material", action="append", default=[])
    start.add_argument("--corpus")
    start.add_argument("--dataset")
    start.add_argument("--mode", choices=("research", "research_and_pilot","harness"), default="research")
    start.add_argument("--input-table", help="Registered CSV ID")
    start.add_argument("--corpus-mode", choices=("provided", "online", "hybrid"))
    follow = commands.add_parser("research-followup")
    follow.add_argument("--session", required=True)
    follow.add_argument("--instruction", required=True)
    follow.add_argument("--material", action="append", default=[])
    follow.add_argument("--select")
    follow.add_argument("--budget", type=json.loads)
    follow.add_argument("--mode", choices=("research", "research_and_pilot","harness"))
    follow.add_argument("--scope", type=json.loads)
    result = commands.add_parser("research-result")
    result.add_argument("--session", required=True)
    result.add_argument("--export", type=Path)
    for p in (start, follow, result):
        p.add_argument("--out", type=Path, default=Path("runs"), help="研究库根目录")


def command(a):
    from . import service

    if a.command == "research-deep":
        req = (
            service.load(a.request)
            if a.request
            else dict(
                question=a.question,
                model_profile=a.model_profile,
                materials=a.material,
                corpus_ref=a.corpus,
                corpus_mode=a.corpus_mode or ("provided" if a.material or a.corpus else "online"),
                mode=a.mode,
                pilot_dataset=a.dataset,
                harness={"dataset":a.input_table} if a.input_table else {},
            )
        )
        r = service.start_research(req, a.out)
    elif a.command == "research-followup":
        r = service.continue_research(
            a.out,
            a.session,
            a.instruction,
            a.material,
            budget=a.budget,
            selected=a.select,
            mode=a.mode,
            scope=a.scope,
        )
    else:
        r = service.get_research(a.out, a.session)
        if a.export:
            with a.export.open("xb") as f:
                f.write(service.export_research(a.out, a.session))
    return {k: r[k] for k in ("session_id","revision","status","workflow_status","goal_status","decision","report","errors","usage") if k in r}, int(
        r["status"] != "completed"
    )
