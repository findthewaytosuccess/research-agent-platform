"""Launch a local research study or run the offline demonstration."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent


def demo(output):
    from reproproof.engine import run_case, replay
    from reproproof.research import investigate

    notes = ROOT / "examples" / "open_question"
    study = investigate(
        "比较材料导热率时，现有记录支持哪些统计核算，还缺哪些实验条件？",
        [notes / "field_note.md", notes / "review_note.md"], "offline", output,
        cases=(ROOT / "examples/table/mean.json",),
    )
    cases = [
        ("ode/pass.json", "supported"), ("ode/coarse.json", "mismatch"),
        ("table/mean.json", "supported"), ("jssp/pass.json", "supported"),
        ("jssp/overlap.json", "mismatch"),
    ]
    results = []
    for name, expected in cases:
        run = run_case(ROOT / "examples" / name, output)
        check = replay(Path(run["run_dir"]))
        results.append({"case": name, "expected": expected, "status": run["status"],
                        "replay": check["status"], "recomputed": check["verification_recomputed"],
                        "run_id": run["run_id"], "run_dir": run["run_dir"]})
    success = all(row["status"] == row["expected"] == row["replay"] and row["recomputed"] for row in results)
    return {"offline_demo_ok": success, "research": study, "checks": results}, 0 if success else 1


def arguments():
    parser = argparse.ArgumentParser(description="ReproProof 通用计算科研工作台")
    cmds = parser.add_subparsers(dest="command", required=True)

    from reproproof.analyst.entry import arguments as analyst_arguments
    analyst_arguments(cmds)
    capabilities = cmds.add_parser("research-capabilities", help="管理研究技能、数据和实验插件")
    capabilities.add_argument("--out", type=Path, default=Path("runs"))
    capabilities.add_argument("--request", type=Path, help="JSON management request; omit to list")
    from reproproof.research_runtime.cli import add_commands
    add_commands(cmds)
    plan = cmds.add_parser("plan-task", help="生成待审核的研究任务依赖图",
                           description="将研究目标保存为任务依赖图，仅生成计划。", allow_abbrev=False)
    plan.add_argument("--question", required=True, help="当前研究目标（最多 1600 字符）")
    plan.add_argument("--out", type=Path, required=True, help="用于保存计划的新目录")
    plan.add_argument("--provider", choices=("offline", "local", "deepseek"), default="offline",
                      help="默认使用离线规则，也可选择规划模型")
    plan.add_argument("--allow-remote", action="store_true", help="允许将当前问题文本发送给 DeepSeek")
    demo_cmd = cmds.add_parser("demo", help="离线运行开放问题和三种实验适配器")
    demo_cmd.add_argument("--out", type=Path, default=Path("runs"))
    branch_cmd = cmds.add_parser("demo-branches", help="实跑缺数据、齐备、执行失败及跨学科分支")
    branch_cmd.add_argument("--out", type=Path, default=Path("runs"))
    agent_cmd = cmds.add_parser("ask", help="自动识别意图，联网调研、RAG综述或构造并核验实验")
    agent_cmd.add_argument("--question", required=True)
    agent_cmd.add_argument("--provider", choices=["auto", "offline", "deepseek", "local"], default="auto")
    agent_cmd.add_argument("--source", type=Path, action="append", default=[])
    agent_cmd.add_argument('--plot-spec',type=Path,help='已明确指标与来源的论文绘图请求 JSON')
    agent_cmd.add_argument("--case", type=Path, action="append", default=[])
    agent_cmd.add_argument("--out", type=Path, default=Path("runs"))
    agent_cmd.add_argument("--no-network", action="store_true")
    agent_cmd.add_argument("--papers", type=int, default=5)
    agent_cmd.add_argument("--embedding", choices=["lexical", "fastembed"], default="fastembed")
    agent_cmd.add_argument("--max-rounds", type=int, default=2)
    agent_cmd.add_argument("--intent-provider", choices=["model", "jev", "auto", "offline"], default="model")
    intent_cmd = cmds.add_parser("intent", help="单独测试意图识别，不抓取或执行实验")
    intent_cmd.add_argument("--question", required=True)
    intent_cmd.add_argument("--provider", choices=["offline", "deepseek", "local"], default="deepseek")
    intent_cmd.add_argument("--intent-provider", choices=["model", "jev", "auto", "offline"], default="model")
    intent_eval = cmds.add_parser("benchmark-intent", help="比较意图分类准确率与实测延迟")
    intent_eval.add_argument("--out", type=Path, default=Path("runs"))
    intent_eval.add_argument("--provider", choices=["offline", "deepseek", "local"], default="deepseek")
    intent_eval.add_argument("--intent-provider", choices=["model", "jev", "auto", "offline"], action="append")
    intent_eval.add_argument("--repeats", type=int, default=1)
    resume_cmd = cmds.add_parser("resume", help="从LangGraph持久化检查点恢复研究")
    resume_cmd.add_argument("study_dir", type=Path)
    resume_cmd.add_argument("--retry-failed", action="store_true", help="从可安全重试的失败节点恢复，保留历史错误")
    retrieve_cmd = cmds.add_parser("library-search", help="从已有知识库检索片段，不调用生成模型")
    retrieve_cmd.add_argument("--query", required=True)
    retrieve_cmd.add_argument("--database", type=Path, default=Path("runs/knowledge/fastembed.sqlite"))
    retrieve_cmd.add_argument("--embedding", choices=["lexical", "fastembed"], default="fastembed")
    retrieve_cmd.add_argument("--limit", type=int, default=5)
    for command in ("mcp-list", "mcp-setup-demo", "mcp-inspect", "mcp-call", "mcp-read", "mcp-prompt"):
        mcp_cmd = cmds.add_parser(command, help="MCP服务器配置、发现与标准协议操作")
        mcp_cmd.add_argument("--config", type=Path, default=Path("runs/mcp.servers.json"))
        if command not in {"mcp-list", "mcp-setup-demo"}:
            mcp_cmd.add_argument("--server", required=True)
        if command == "mcp-call":
            mcp_cmd.add_argument("--tool", required=True)
            mcp_cmd.add_argument("--arguments", default="{}", help="JSON对象")
        if command == "mcp-read":
            mcp_cmd.add_argument("--uri", required=True)
        if command == "mcp-prompt":
            mcp_cmd.add_argument("--name", required=True)
            mcp_cmd.add_argument("--arguments", default="{}", help="JSON字符串映射")
    agent_cmd.add_argument("--mcp-config", type=Path, default=Path("runs/mcp.servers.json"))
    agent_cmd.add_argument("--mcp-server", action="append", default=[])
    agent_cmd.add_argument("--paper", action="append", default=[], help="arXiv/DOI/文库library:id或本地文件")
    agent_cmd.add_argument("--paired-spec", type=Path, help="配对设计 JSON（parameters、claim），数据取自本轮 CSV")
    agent_cmd.add_argument("--project-id", help="同一研究项目的稳定标识（可在后续提问中复用）")
    agent_cmd.add_argument("--source-scope", choices=["auto", "selected", "expand"], default="auto", help="只读指定资料，或保留指定资料并扩展检索")
    agent_cmd.add_argument("--collection", default="默认文库")
    agent_cmd.add_argument("--plan-only", action="store_true", help="论文复现只制定方案，不执行")
    agent_cmd.add_argument('--idea',help='Idea库中的idea_id')
    agent_cmd.add_argument('--manuscript',help='已有文稿run目录，用于自主排版')
    cmds.add_parser('skills',help='列出平台运行时可用的项目skill')
    formatting=cmds.add_parser('format-paper',help='读取skill并自主检查和修复已有文稿排版')
    formatting.add_argument('--source',required=True,help='输出目录内已有文稿run路径')
    formatting.add_argument('--request',required=True);formatting.add_argument('--out',type=Path,default=Path('runs'))
    formatting.add_argument('--provider',choices=['auto','offline','deepseek','local'],default='offline')
    cmds.add_parser('tools',help='查看实际接入的科研工具和依赖状态')
    idea_create=cmds.add_parser('idea-create',help='从JSON创建有版本的研究idea')
    idea_create.add_argument('--file',type=Path,required=True);idea_create.add_argument('--out',type=Path,default=Path('runs'))
    idea_list=cmds.add_parser('idea-list',help='列出idea库');idea_list.add_argument('--out',type=Path,default=Path('runs'))
    writing=cmds.add_parser('write-paper',help='从idea与已核验实验生成LaTeX和Word')
    writing.add_argument('--idea',required=True);writing.add_argument('--provider',choices=['auto','offline','deepseek','local'],default='auto')
    writing.add_argument('--formats',nargs='+',choices=['latex','docx'],default=['latex','docx'])
    writing.add_argument('--diagram',choices=['svg','visio','none'],default='svg');writing.add_argument('--out',type=Path,default=Path('runs'))
    writing.add_argument('--no-compile',action='store_true')
    writing.add_argument('--request',default='',help='写作/排版要求；包含长篇或extended时启用逐节写作闭环')
    cmds.add_parser('templates',help='查看已校验的会刊模板')
    for command in (formatting,writing,agent_cmd):
        command.add_argument('--template',dest='template_id')
        command.add_argument('--template-stage',choices=['default','review','final'],default='default')
        command.add_argument('--submission-id',default='')
    for name in ('plot','diagram'):
        fig=cmds.add_parser(name,help='执行声明式科研绘图工具')
        fig.add_argument('--spec',type=Path,required=True);fig.add_argument('--out',type=Path,default=Path('runs/figures'))
        if name=='diagram':fig.add_argument('--engine',choices=['svg','visio'],default='svg')
    pf=cmds.add_parser('paper-figure',help='有来源、精确核验的统计图与可编辑方法图')
    pf.add_argument('--request',type=Path);pf.add_argument('--out',type=Path,default=Path('runs/figures'))
    pf.add_argument('--resume',type=Path);pf.add_argument('--patch',type=Path)
    repro = cmds.add_parser("reproduce", help="论文条件提取、方案、预检、受限实验和独立核验")
    repro.add_argument("--question", default="复现指定论文中的可用受限子实验，先规划再执行。")
    repro.add_argument("--paper", action="append", default=[])
    repro.add_argument("--source", action="append", type=Path, default=[])
    repro.add_argument("--provider", choices=["offline", "deepseek", "local"], default="offline")
    repro.add_argument("--out", type=Path, default=Path("runs"))
    repro.add_argument("--plan-only", action="store_true")
    repro.add_argument("--no-network", action="store_true")
    rep_continue = cmds.add_parser("reproduce-continue", help="校验冻结方案后继续执行，不重新规划")
    rep_continue.add_argument("study_dir", type=Path)
    rep_replay = cmds.add_parser("reproduction-replay", help="独立重放已完成的论文子实验")
    rep_replay.add_argument("run_dir", type=Path)
    cmds.add_parser("reproduction-recipes", help="列出审核过的论文复现配方及范围")
    organize = cmds.add_parser("organize", help="整理已有文献并导出BibTeX和证据矩阵")
    organize.add_argument("--documents", type=Path)
    organize.add_argument("--source", type=Path, action="append", default=[])
    organize.add_argument("--collection", default="默认文库")
    organize.add_argument("--out", type=Path, default=Path("runs"))
    lib_cmd = cmds.add_parser("library-list", help="查询持久化文献库")
    lib_cmd.add_argument("--database", type=Path, default=Path("runs/library.sqlite"))
    lib_cmd.add_argument("--collection")
    lib_cmd.add_argument("--query", default="")
    research = cmds.add_parser("research", help="用本地材料或联网题录研究任意计算科研问题")
    research.add_argument("--question", required=True)
    research.add_argument("--source", action="append", default=[], type=Path, help="可重复；每项一份本地材料")
    research.add_argument("--discover", action="store_true", help="联网查询候选出版物")
    research.add_argument("--query", help="指定 Crossref 检索词；默认使用研究问题")
    research.add_argument("--case", action="append", default=[], type=Path, help="可重复；指定要执行或核验的子实验")
    research.add_argument("--provider", choices=["offline", "deepseek", "local"], default="offline")
    research.add_argument("--out", type=Path, default=Path("runs"))
    research.add_argument("--max-actions", type=int, default=16)
    research.add_argument("--max-experiments", type=int, default=2)
    research.add_argument("--policy", choices=["adaptive", "fixed"], default="adaptive")
    paired = cmds.add_parser("compare-paired", help="对长表 CSV 做逐单位配对比较并独立重放")
    paired.add_argument("csv", type=Path)
    paired.add_argument("--candidate", required=True)
    paired.add_argument("--baseline", action="append", required=True, help="可重复，各口径选表现最好的基线")
    paired.add_argument("--direction", choices=["lower", "higher"], required=True)
    paired.add_argument("--rule", choices=["mean", "best"], required=True)
    paired.add_argument("--min-win-rate", type=float, required=True)
    for col, default in (("unit", "unit"), ("method", "method"), ("repeat", "repeat"), ("value", "value")):
        paired.add_argument(f"--{col}-column", default=default)
    paired.add_argument("--candidate-repeats", type=int, default=1)
    paired.add_argument("--baseline-repeats", type=int)
    paired.add_argument("--missing", choices=["reject", "complete"], default="reject")
    paired.add_argument("--out", type=Path, default=Path("runs"))
    evaluate = cmds.add_parser("evaluate", help="固定顺序与证据驱动策略的同工具预算对照")
    evaluate.add_argument("--out", type=Path, default=Path("runs"))
    evaluate.add_argument("--provider", choices=["offline", "deepseek", "local"], default="offline")
    evaluate.add_argument("--max-actions", type=int, default=16)
    evaluate.add_argument("--max-experiments", type=int, default=2)
    web = cmds.add_parser("serve", aliases=["serve-auth"], help="启动含账号登录的科研工作台")
    web.add_argument("--out", type=Path, default=Path("runs"))
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--no-local-models", action="store_true", help="本次服务使用远程模型或离线模式，并以 BM25 检索")
    search = cmds.add_parser("search", help="联网查 Crossref 题录并保存为 Markdown 材料")
    search.add_argument("--query", required=True)
    search.add_argument("--limit", type=int, default=5)
    search.add_argument("--out", required=True, type=Path)
    return parser.parse_args()


def main():
    args = arguments()
    try:
        from reproproof.research_runtime.cli import OPTIONS, execute as workflow_command
        if args.command == "research-capabilities":
            from reproproof.harness.manage import manage
            print(json.dumps(manage(args.out,json.loads(args.request.read_bytes()) if args.request else {}),ensure_ascii=False,indent=2))
            return 0
        if args.command in ("research-deep","research-followup","research-result"):
            from reproproof.analyst.entry import command
            result,rc=command(args)
        elif args.command in OPTIONS:
            result, rc = workflow_command(args)
        elif args.command == "plan-task":
            from reproproof.task_plan import plan_task
            result = plan_task(args.question, args.out, provider=args.provider, allow_remote=args.allow_remote)
            rc = 0
        elif args.command=='templates':
            from reproproof.template_registry import list_templates
            result={'templates':list_templates()};rc=0
        elif args.command=='skills':
            from reproproof.skill_runtime import list_skills
            result={'skills':list_skills()};rc=0
        elif args.command=='format-paper':
            from reproproof.formatting_agent import format_manuscript
            result=format_manuscript(args.request,args.source,args.out,provider=args.provider,template_id=args.template_id,template_stage=args.template_stage,submission_id=args.submission_id);rc=0 if result['status']=='completed' else 2
        elif args.command=='tools':
            from reproproof.authoring_runtime import tools_inventory
            result=tools_inventory();rc=0
        elif args.command in {'idea-create','idea-list'}:
            from reproproof.ideas import IdeaStore
            store=IdeaStore(args.out/'ideas.sqlite')
            result=store.create(json.loads(args.file.read_text(encoding='utf-8'))) if args.command=='idea-create' else {'ideas':store.list()};rc=0
        elif args.command=='write-paper':
            from reproproof.manuscript import write_paper
            result=write_paper(args.idea,args.out,provider=args.provider,formats=args.formats,diagram_engine=args.diagram,compile_latex=not args.no_compile,template_id=args.template_id,template_stage=args.template_stage,submission_id=args.submission_id,formatting_request=args.request);rc=2 if result['status']=='blocked' else 0
        elif args.command=='paper-figure':
            from reproproof.paper_figures.runner import run_figure,load_request
            spec=load_request(args.request) if args.request else None
            result=run_figure(spec,args.out,resume=args.resume,patch=json.loads(args.patch.read_text(encoding='utf-8')) if args.patch else None)
            rc=0 if result['status']=='completed' else 2
        elif args.command in {'plot','diagram'}:
            from reproproof.figures import create_plot,create_diagram
            spec=json.loads(args.spec.read_text(encoding='utf-8'))
            result=create_plot(spec,args.out) if args.command=='plot' else create_diagram(spec,args.out,args.engine)
            rc=0 if result['status'] in {'created','completed'} else 2
        elif args.command == "reproduce":
            from reproproof.reproduction import reproduce
            result = reproduce(args.question,args.out,paper_refs=args.paper,sources=args.source,provider=args.provider,
                               network=not args.no_network,execute=not args.plan_only,library_path=args.out/"library.sqlite")
            rc = 2 if result["status"] in {"blocked","verification_failed"} else 0
        elif args.command == "reproduce-continue":
            from reproproof.reproduction import reproduce
            result = reproduce("",Path("runs"),resume=args.study_dir,continue_execution=True)
            rc = 2 if result["status"] in {"blocked","verification_failed"} else 0
        elif args.command == "reproduction-replay":
            from reproproof.reproduction_runner import replay_recipe
            result = replay_recipe(args.run_dir)
            rc = 0 if result["status"] == "supported" else 2
        elif args.command == "reproduction-recipes":
            from reproproof.reproduction_runner import list_recipes
            result={"recipes":list_recipes()};rc=0
        elif args.command == "organize":
            from reproproof.library import organize_documents, documents_from_paths
            documents=args.documents if args.documents else documents_from_paths(args.source)
            result=organize_documents(documents,args.out/"library.sqlite",args.out,args.collection);rc=0
        elif args.command == "library-list":
            from reproproof.library import LiteratureLibrary
            result={"papers":LiteratureLibrary(args.database).list(collection=args.collection,query=args.query)};rc=0
        elif args.command.startswith("mcp-"):
            import asyncio
            from reproproof.mcp_client import MCPHub, load_config, write_config
            if args.command == "mcp-setup-demo":
                config = load_config(args.config, ROOT)
                example = load_config(ROOT / "mcp.servers.example.json", ROOT)
                config["servers"].setdefault("research-demo", example["servers"]["research-demo"])
                write_config(args.config, config, ROOT)
            hub = MCPHub(args.config, ROOT)
            if args.command in {"mcp-list", "mcp-setup-demo"}:
                result = hub.describe()
            elif args.command == "mcp-inspect":
                result = asyncio.run(hub.inspect(args.server))
            elif args.command == "mcp-call":
                result = asyncio.run(hub.call_tool(args.server, args.tool, json.loads(args.arguments)))
            elif args.command == "mcp-read":
                result = asyncio.run(hub.read_resource(args.server, args.uri))
            else:
                result = asyncio.run(hub.get_prompt(args.server, args.name, json.loads(args.arguments)))
            rc = 2 if result.get("isError") else 0
        elif args.command == "ask":
            from reproproof.agent import run_agent
            paired_spec = None
            if args.paired_spec:
                spec = json.loads(args.paired_spec.read_text(encoding="utf-8-sig"))
                if not isinstance(spec, dict) or spec.get("adapter", "paired_comparison") != "paired_comparison" or not {"parameters","claim"} <= spec.keys():
                    raise ValueError("--paired-spec requires a paired comparison protocol with parameters and claim")
                paired_spec = {"parameters":spec["parameters"], "claim":spec["claim"]}
                if args.case:
                    raise ValueError("请选择 --paired-spec 或 --case 一种实验来源。")
            result = run_agent(args.question, args.out, provider=args.provider, sources=args.source,
                               project_id=args.project_id, source_scope=args.source_scope, paired_spec=paired_spec,
                               plot_request=__import__('reproproof.paper_figures.runner',fromlist=['load_request']).load_request(args.plot_spec) if args.plot_spec else None,
                               cases=args.case, network=not args.no_network, paper_limit=args.papers,
                               embedding=args.embedding, max_rounds=args.max_rounds, intent_provider=args.intent_provider,
                               mcp_config=args.mcp_config, mcp_servers=args.mcp_server,
                               paper_refs=args.paper,collection=args.collection,reproduction_execute=not args.plan_only,idea_id=args.idea,manuscript_run=args.manuscript,template_id=args.template_id,template_stage=args.template_stage,submission_id=args.submission_id)
            rc = 2 if result["status"] in {"partial","blocked","verification_failed"} else 0
        elif args.command == "intent":
            from reproproof.intent import route_intent
            result = route_intent(args.question, args.provider, args.intent_provider)
            rc = 0
        elif args.command == "benchmark-intent":
            from reproproof.intent_benchmark import benchmark_intents
            result = benchmark_intents(args.out, args.provider, tuple(args.intent_provider or ["model", "jev"]), args.repeats)
            rc = 0
        elif args.command == "resume":
            from reproproof.agent import run_agent
            result = run_agent("", resume=args.study_dir, retry_failed=args.retry_failed)
            rc = 2 if result["status"] == "partial" else 0
        elif args.command == "library-search":
            from reproproof.rag import RagStore
            with RagStore(args.database, embedding=args.embedding, cache_dir=ROOT / ".cache/embeddings") as store:
                result = {"hits": store.search(args.query, limit=args.limit), "index": store.stats()}
            rc = 0
        elif args.command == "demo":
            result, rc = demo(args.out)
        elif args.command == "demo-branches":
            from reproproof.demonstration import demonstrate
            result = demonstrate(ROOT, args.out)
            rc = 0 if result["branch_demo_ok"] else 1
        elif args.command == "research":
            from reproproof.research import investigate
            if args.query and not args.discover:
                raise ValueError("--query 与 --discover 配合使用。")
            query = (args.query or args.question) if args.discover else ""
            result = investigate(args.question, args.source, args.provider, args.out, query, args.case,
                                 max_actions=args.max_actions, max_experiments=args.max_experiments,
                                 policy=args.policy)
            rc = 0
        elif args.command == "compare-paired":
            from reproproof.paired_study import run_paired
            params = {k: getattr(args, k) for k in ("unit_column", "method_column", "repeat_column",
                                                     "value_column", "candidate", "direction", "missing", "candidate_repeats")}
            params["baselines"] = args.baseline
            if args.baseline_repeats is not None:
                params["baseline_repeats"] = args.baseline_repeats
            claim = {"rule": args.rule, "min_win_rate": args.min_win_rate}
            result = run_paired(args.csv, args.out, params, claim)
            rc = 0 if result["status"] in {"supported", "mismatch"} else 2
        elif args.command == "evaluate":
            from reproproof.evaluation import evaluate
            result = evaluate(ROOT, args.out, args.provider, args.max_actions, args.max_experiments)
            rc = 0
        elif args.command in ("serve", "serve-auth"):
            import os
            os.environ.setdefault("REPROPROOF_PROVIDER_HEALTH_DB",str(Path(args.out).resolve()/".provider-health.sqlite"))
            if args.no_local_models:
                import os
                os.environ["REPROPROOF_NO_LOCAL_MODELS"] = "1"
                os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
                for name in ("LOCAL_MODEL_NAME", "LOCAL_VISION_MODEL_NAME"):
                    os.environ.pop(name, None)
            from reproproof.web import serve
            serve(ROOT, args.out, args.port)
            return 0
        else:
            from reproproof.catalog import search, bibliography
            records = search(args.query, args.limit)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            with args.out.open("x", encoding="utf-8") as handle:
                handle.write(bibliography(args.query, records))
            result = {"provider": "Crossref", "records": len(records), "output": str(args.out),
                      "kind": "bibliographic_metadata"}
            rc = 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
