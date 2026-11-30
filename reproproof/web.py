"""Loopback research UI with explicit model and public-literature controls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import html
import socket
import json
import re
from pathlib import Path
import threading
import time
from urllib.parse import quote, unquote, urlsplit


SOURCE_SUFFIXES = {".md", ".txt", ".csv"}
ARTIFACT_NAMES = {
    'export-checks.json',
    'render.stderr.log','render.stdout.log','latex.stderr.log','latex.stdout.log',
    'element-map.json',
    'figure.drawio','plot_data.csv','plot_data.json','data-overview.json','prepared.json','render.py','request.json','input-identity.json','numeric-checks.json','caption-checks.json','caption.txt','render-calls.json','artist-data.json','layout-review.json','method-graph.json','method-sources.json','method-artists.json','paper-checks.json','template-dimensions.json','reference-style.json','local-edit.json','df-statistics.json','df-mean.csv','df-best.csv','experiment-verification.json','candidate-manifest.json','published.json',
    'figure-source.zip','figure-mcp.json',
    'figure-report.md','figure-result.json','figure-spec.json','figure-scene.json','figure-plan.json','figure-trace.json','figure-checks.json','figure-model-calls.json',
    'diagram.pptx','powerpoint-preview.png','powerpoint-render.pdf','visio-preview.png','visio-export.svg','template-request.json','pptx-result.json','visio-result.json',
    'writing-loop.json','writing-model-calls.json','writing-preflight.json','writing-provenance.json',
    'writing-section-plan.json','compile-recovery.json','latex-attempt-1.log','latex-attempt-2.log',
    'template-origin.json','manuscript-bundle.zip','latex-build-0.log','template-export.stderr.log',
    'vision-review.json','vision-configuration.json','font-preflight.json',
    "project-tasks.json", "research.md", "plan.json", "sources.json", "corpus.txt", "checks.json",
    "trace.json", "state.json", "protocol.json", "observation.json",
    "verification.json", "receipt.json", "report.md", "snapshot.json",
    "manifest.json", "INCOMPLETE.txt", "discovered-papers.md", "decisions.json",
    "intent.json", "documents.json", "papers.json", "index.json", "retrieval.json", "synthesis.json",
    "research_report.md", "method-comparison.json", "evidence.md", "comparison.csv", "claim_support.json",
    "result.json", "graph-trace.json", "progress.json", "protocol-proposal.json", "graph.mmd", "synthesis-attempts.json",
    "source.txt", "metadata.json", "mcp-results.json", "mcp-summary.json", "conversation-context.json",
    "plan.html", "report.html", "plan.md", "plan-sources.json", "reproduction-plan.json", "reproduction-sources.json",
    "reproduction-trace.json", "reproduction-result.json", "reproduction-verification.json", "preflight.json",
    "execution.json", "environment.json", "metrics.json", "curves.png", "curves.svg", "trajectories.csv",
    "plan-citations.json", "plan-attempts.json", "execution-authorization.json", "acquisition-errors.json",
    "paper.pdf", "input-source.pdf",
    "stdout.log", "stderr.log", "library-result.json", "references.bib", "evidence-matrix.md", "evidence-matrix.csv", "library.json",
    "manuscript.tex", "manuscript.docx", "manuscript.pdf", "manuscript.json", "manuscript-draft.json", "manuscript-source.json",
    "writing-report.md", "writing-result.json", "writing-trace.json", "writing-audit.json", "writing-evidence.json", "writing-attempts.json", "writing-failure.json",
    "manuscript-latex.zip", "visual-review.json",
    "export-manifest.json", "idea-snapshot.json", "figures.json", "figure.png", "figure.svg", "figure.pdf", "figure.json", "figure-manifest.json",
    "diagram.vsdx", "diagram.png", "diagram.svg", "diagram.json", "diagram-manifest.json", "render-manifest.json",
    "formatting-plan.json", "skill-snapshot.json", "formatting-trace.json", "formatting-result.json", "formatting-report.md",
    "layout-checks.json", "repair-record.json", "source-snapshot.json", "source-validation.json", "check-result.json",
}


STATIC_DIR = Path(__file__).with_name("static")


def template_options(value):
    if not any(k in value for k in ('template_id','template_stage','submission_id')):return {}
    from .template_registry import get_template
    selected=value.get('template_id') or None
    if selected:get_template(selected)
    stage=value.get('template_stage','default');submission=value.get('submission_id','')
    if not isinstance(stage,str) or stage not in {'default','review','final'}:raise ValueError('无效投稿阶段。')
    if not isinstance(submission,str) or not re.fullmatch(r'[A-Za-z0-9-]{0,32}',submission):raise ValueError('投稿编号格式无效。')
    return {'template_id':selected,'template_stage':stage,'submission_id':submission}


def artifact_name(name):
    return name in ARTIFACT_NAMES or bool(re.fullmatch(r'(?:figure|equation)-\d{2}\.(?:png|jpg|jpeg|pdf)|(?:paper-)?page-\d+\.png',name))


def chat_answer(result, study, report_text):
    """Keep audit details in artifacts; show task-level answers in the conversation."""
    from .project_tasks import metric_summary
    tasks=result.get("project_tasks") or []
    if result.get("decision") and len(tasks)<=2:
        return result["decision"]["text"]
    labels={"review":"资料取证","experiment":"实验核验","report":"研究报告"}
    if len(tasks)>2:
        lines=([result["decision"]["text"],""] if result.get("decision") else [])+["**研究任务进度**"]
        for task in tasks:
            lines.append("- "+labels.get(task["task"],task["task"])+" · "+task["status"]+(" · "+task["reason"] if task.get("reason") else ""))
        lines.extend(["","**报告摘录**"])
        # Preserve actual, quoted literature findings alongside the scoped experimental result.
        synthesis_path=study/"synthesis.json"
        if synthesis_path.is_file():
            summary=json.loads(synthesis_path.read_text(encoding="utf8"))
            for item in summary.get("claims",[]) + summary.get("comparisons",[]):
                lines.append("- "+item["statement"])
                for ev in item.get("evidence",[]):
                    lines.append("  - "+ev["quote"]+" ["+ev["chunk_id"]+"]")
        for c in result.get("subclaims",[]):
            lines.append("- "+c.get("case_file","实验")+" · "+c["status"]+" · "+c.get("reason",""))
            if c.get("verification_recomputed"):
                lines.append("  - "+metric_summary(c.get("metrics",{}))+" ["+c["run_id"]+"]")
        if result.get("status")!="completed":lines.extend(["",result.get("stop_reason","仍有待完成任务。")])
        return "\n".join(lines)
    if result.get('figure'):return result['figure']['answer']
    if (result.get("mcp") or {}).get("handled"):
        return result["mcp"]["answer"]
    formatting=result.get('formatting') or (result.get('writing') or {}).get('formatting') or (result if 'skill' in result and 'checks' in result else None)
    if formatting:
        if formatting.get('template_id'):
            writing=result.get('writing') or (result if result.get('idea_id') else {})
            return writing.get('answer') or formatting.get('answer','请查看模板报告。')
        checks=formatting.get('checks') or {}
        status=checks.get('status','not_run') if isinstance(checks,dict) else 'not_run'
        label={'passed':'机器检查通过','failed':'机器检查发现待修正项','blocked':'机器检查受阻','not_run':'机器检查尚未完成'}.get(status,'请查看检查记录')
        return formatting.get('answer','已处理排版请求。')+'\n\n'+label+'。自动检查覆盖已登记的字体、表格和页面规则；最终视觉与投稿要求仍需作者审阅。'
    writing=result.get('writing') or (result if result.get('status')=='draft_ready' else None)
    if writing and writing.get('answer'):
        if writing.get('status')!='draft_ready':return writing['answer']
        audit=writing.get('audit',{})
        latex_labels={'compiled':'PDF已编译','fonts_missing':'缺少所选字体，PDF尚未编译','compiler_missing':'源码已生成，尚缺编译器','source_ready':'源码已生成，尚未编译',
                      'bibliography_compiler_missing':'尚缺参考文献编译器','failed':'编译未完成，请查看导出记录',
                      'compiled_output_missing_or_changed':'已有PDF缺失或变化，需重新核对','not_requested':'未请求'}
        word_labels={'not_requested':'未请求','render_required':'Word已生成，待渲染检查',
                     'fonts_missing':'Word已生成，缺少所选字体，尚未检查版式','rendered_pending_visual_review':'Word已生成页面预览，待检查版式','render_failed':'Word预览生成失败，需检查版式',
                     'visually_verified':'Word版式已检查','visual_review_passed':'Word版式已检查'}
        latex=latex_labels.get(audit.get('latex_compile_status','not_requested'),'请查看导出记录')
        word=word_labels.get(audit.get('docx_layout_status','not_requested'),'请查看排版记录')
        return writing['answer']+'\n\nLaTeX：'+latex+'；Word：'+word+'。'
    if result.get("reproduction"):
        repro=result["reproduction"]; plan=repro.get("plan",{})
        label={"subexperiment_mismatch":"子实验未满足冻结主张","partial_reproduction":"局部复现完成","plan_only":"方案已生成，尚未执行","verification_failed":"核验未通过","blocked":"流程受阻"}.get(repro["status"],repro["status"])
        lines=["已生成论文复现方案，并按固定阶段处理。", "", "**复现状态："+label+"**。", "",
               str(plan.get("claim_boundary", "尚缺明确论文目标。")), "", repro["stop_reason"]]
        if repro.get("verification"):
            lines += ["", "独立核验："+str(repro["verification"].get("status", "未完成"))+"。"+str(repro["verification"].get("reason",""))+"。完整轨迹、图表和回执见证据。"]
        lines += ["", "点击下方“排版复现方案”查看实验矩阵、参数来源、预算与验收标准。"]
        return "\n".join(lines)
    if result.get("organized"):
        org=result["organized"]; counts=org.get("ingest",{})
        records = counts.get("records", [])
        from .resource_reporting import scholarly_source_notice
        notice = scholarly_source_notice(result.get("search_providers", []))
        if not records:
            return "\n".join(filter(None, [result.get("stop_reason") or "本轮未取得可入库的文献。", notice]))
        full = sum(p.get("access_level") == "fulltext" for p in records)
        lines = [f"已整理文献到 **{org.get('collection','文库')}**。本轮归档 {len(records)} 篇，已有全文 {full} 篇，待补全文 {len(records) - full} 篇。", ""]
        from .analyst.literature_view import reference
        lines.extend(f"- {reference(p)}" for p in records[:12])
        lines.extend(["", f"新增 {counts.get('added',0)} 篇，更新 {counts.get('updated',0)} 篇。在文献库中可下载原文、补入 PDF 或导出引用。"])
        skipped = sum(isinstance(e, dict) and e.get("node") == "acquire_explicit" for e in result.get("errors", []))
        if skipped:
            lines.append(f"另有 {skipped} 个指定标识未取得题录，详情见检索记录。")
        if notice:
            lines.append(notice)
        return "\n".join(lines)
    claims = result.get("subclaims", [])
    if claims:
        lines = [("已完成本轮研究中的实验核验。" if result.get("status")!="partial" else "部分实验已核验。"+result.get("stop_reason","")), ""]
        for claim in claims:
            lines += [f"- **{claim.get('case_file', '实验')}**：{claim['status']}。{claim.get('reason', '')}"]
            if claim.get("verification_recomputed"):
                lines += ["  - 独立核验指标：" + metric_summary(claim.get("metrics",{}))]
        lines += ["", "结论仅适用于本轮输入、方法和容差；完整协议与回执可在“证据”中查看。"]
        return "\n".join(lines)
    if result.get("answer") and result.get("intent", {}).get("intent") in {"literature_review", "evidence_review"}:
        return result["answer"]
    path = study / "synthesis.json"
    if path.is_file():
        synthesis = json.loads(path.read_text(encoding="utf-8"))
        lines = ["已根据本轮取阅的资料整理研究结果。", ""]
        if result.get("status") in {"needs_evidence","partial"}:
            lines.extend([result.get("stop_reason","尚有待完成的研究步骤。"),""])
        hits_path = study / "retrieval.json"
        hits = {h["chunk_id"]: h for h in json.loads(hits_path.read_text(encoding="utf-8"))} if hits_path.is_file() else {}
        for heading, key in (("文献发现", "claims"), ("证据比较", "comparisons")):
            if synthesis.get(key):
                lines += ["### " + heading, ""]
                for item in synthesis[key]:
                    if item.get("methods"):
                        from .method_comparison import format_methods
                        lines.extend([format_methods(item), ""])
                        continue
                    references = []
                    for ev in item["evidence"]:
                        hit = hits.get(ev["chunk_id"], {})
                        if hit.get("url"):
                            link = f"[{hit['title']}]({hit['url']})"
                            if link not in references:
                                references.append(link)
                    lines += ["- " + item["statement"] + (" " + "、".join(references) if references else "")]
                lines += [""]
        if synthesis.get("method_review") and (study / "documents.json").is_file():
            from .analyst.literature_view import reference
            covered = {m["document_id"] for c in synthesis["comparisons"] for m in c.get("methods", [])}
            others = [p for p in json.loads((study/"documents.json").read_bytes()) if p["id"] not in covered]
            if others:
                lines.extend(["### 其他已取阅文献", "", *["- " + reference(p) for p in others], ""])
        if synthesis.get("hypotheses"):
            lines += ["### 待检假设与下一步", ""]
            for h in synthesis["hypotheses"]:
                lines += ["- " + h["statement"], "  - 下一步：" + h["next_experiment"], "  - 反驳条件：" + h["falsification"]]
        if synthesis.get("gaps"):
            lines += ["", "### 还缺哪些证据", ""] + ["- " + gap for gap in synthesis["gaps"]]
        lines += ["", "这些是文献归纳及待检方案。全文、摘要、逐字摘录和获取限制可在“证据”中核对。"]
        return "\n".join(lines)
    return result.get("stop_reason") or report_text


def artifact_path(out: Path, name: str) -> Path:
    """Constrain both paths and filenames, including resolved symlinks."""
    if "\\" in name or "\x00" in name or ".." in name.split("/"):
        raise ValueError("不允许的证据路径。")
    path = (out / name).resolve()
    if not path.is_relative_to(out.resolve()) or not path.is_file():
        raise ValueError("证据文件不存在或超出输出目录。")
    if path.is_relative_to((out/"private-uploads").resolve()) or not artifact_name(path.name):
        raise ValueError("此文件不是可展示的研究证据。")
    return path


def artifact_body_html(body: str, current: Path, out: Path) -> str:
    """Make generated Markdown evidence links clickable without trusting HTML."""
    parts=[];position=0
    for match in re.finditer(r'\[([^\]\n]{1,500})\]\(([^)\n]{1,2048})\)',body):
        parts.append(html.escape(body[position:match.start()]))
        target=match.group(2).strip();href=None
        try:
            url=urlsplit(target)
            if url.scheme in {'http','https'} and url.hostname and not url.username and not url.password:
                href=target
            elif not url.scheme and not url.netloc and not target.startswith('/'):
                resolved=(current.parent/unquote(url.path)).resolve()
                relative=resolved.relative_to(out.resolve()).as_posix()
                artifact_path(out,relative)
                href='/artifacts/'+quote(relative,safe='/')
                if url.fragment:href+='#'+quote(unquote(url.fragment),safe='')
        except (ValueError,OSError):pass
        parts.append('<a href="'+html.escape(href,quote=True)+'" rel="noopener noreferrer">'+html.escape(match.group(1))+'</a>' if href else html.escape(match.group(0)))
        position=match.end()
    parts.append(html.escape(body[position:]))
    return ''.join(parts)


class Workbench:
    """Persistent application services shared by all FastAPI routers."""

    def __init__(self, root, out, *, executor=None):
        self.root, self.out = Path(root).resolve(), Path(out).resolve()
        self.sources, self.cases = {}, {}
        examples = self.root / "examples"
        for path in sorted(examples.rglob("*")):
            if not path.is_file() or not path.resolve().is_relative_to(examples.resolve()):
                continue
            relative = path.relative_to(examples).as_posix()
            if path.suffix in SOURCE_SUFFIXES:
                self.sources[relative] = path
            elif path.suffix == ".json":
                try:
                    data = json.loads(path.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict) and isinstance(data.get("adapter"), str):
                    self.cases[relative] = path
        from .mysql_chat_store import configured_store
        self.out.mkdir(parents=True, exist_ok=True)
        self.chat_store = configured_store(self.out / "chat-history.sqlite")
        from .chat_uploads import ChatUploads
        self.uploads=ChatUploads(self.out/"private-uploads")
        # Persist privacy before private titles/questions enter chat history.
        # A failed export or process restart must not erase this boundary.
        with closing(self.chat_store._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS chat_privacy(chat_id TEXT PRIMARY KEY, private_input INTEGER NOT NULL CHECK(private_input=1))")
        from .library import LiteratureLibrary
        self.library = LiteratureLibrary(self.out / "library.sqlite")
        from .ideas import IdeaStore
        self.ideas=IdeaStore(self.out/'ideas.sqlite')
        self.mcp_config = self.out / "mcp.servers.json"
        self.jobs, self.lock = {}, threading.Lock()
        self.paper_cancel={}
        self.closing=threading.Event()
        from .conversation import Conversation
        self.conversation=Conversation(self)
        with self.conversation.mem.db() as db:
            pending=list(db.execute("""SELECT m.id,m.chat_id FROM messages m WHERE role='assistant'
                AND json_extract(metadata_json,'$.status') IN ('pending','running')
                AND NOT EXISTS(SELECT 1 FROM cm_turn t WHERE t.assistant_id=m.id)"""))
        for message in pending:
            self.chat_store.set_message(message["id"],"服务已重启，上次研究未取得最终回复。已保存的证据仍保留，可重新发送请求。",status="failed",chat_id=message["chat_id"])
        from .auth.access import ContextExecutor
        self.executor = executor or ContextExecutor(max_workers=2, thread_name_prefix="research")

    def close(self):
        self.closing.set()
        self.executor.shutdown(wait=True)

    def mark_private_chat(self,chat_id):
        with closing(self.chat_store._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO chat_privacy(chat_id,private_input) VALUES(?,1)",(chat_id,))

    def chat_is_private(self,chat_id):
        with closing(self.chat_store._connect()) as db:
            return db.execute("SELECT 1 FROM chat_privacy WHERE chat_id=?",(chat_id,)).fetchone() is not None

    def resolve_manuscript_id(self,value):
        from .manuscript_sources import resolve_manuscript
        if not isinstance(value,str) or not value or len(value)>1000 or '\\' in value or ':' in value or '..' in value.split('/') or value.startswith('/'):
            raise ValueError('请选择工作台已登记的文稿。')
        return resolve_manuscript(value,self.out)

    def manuscript_for_message(self,message):
        """Resolve only sources associated with this message, never another chat."""
        from .manuscript_sources import resolve_manuscript
        value=message.get('result') or {}; candidates=[]
        if value.get('manuscript_run'):candidates.append(value['manuscript_run'])
        nested=(value.get('writing') or {}).get('formatting') or {}
        if nested.get('study_dir'):candidates.append(nested['study_dir'])
        for key in ('formatting','writing'):
            if isinstance(value.get(key),dict) and value[key].get('study_dir'):candidates.append(value[key]['study_dir'])
        if value.get('study_dir'):candidates.append(value['study_dir'])
        for artifact in message.get('artifacts',[]):
            url=artifact.get('url','')
            if url.startswith('/artifacts/'):
                relative=unquote(urlsplit(url).path.removeprefix('/artifacts/'))
                if Path(relative).name in {'manuscript.json','manuscript-source.json'}:candidates.append(self.out/Path(relative).parent)
        for candidate in candidates:
            try:return resolve_manuscript(candidate,self.out)
            except (ValueError,OSError,TypeError):continue
        return None

    def latest_chat_manuscript(self,chat_id):
        chat=self.chat_store.get(chat_id) if chat_id else None
        for message in reversed((chat or {}).get('messages',[])):
            if message.get('role')=='assistant':
                source=self.manuscript_for_message(message)
                if source:return source
        return None

    def execute_job(self, job_id, arguments):
        with self.lock:
            self.jobs[job_id].update(status="running", message="正在读取资料、检查候选协议并选择下一步；实际动作记录将在完成后展示。")
        try:
            from .auth.access import active_access
            if active_access.get() is not None:
                active_access.get().credential()
            if arguments.get('paper_figure_job'):
                from .paper_figures.web_api import execute
                result=execute(self,job_id,arguments)
            elif arguments.get('formatting_job'):
                from .formatting_agent import format_manuscript
                def formatting_progress(event):
                    with self.lock:
                        self.jobs[job_id].update(message=event.get('message','正在按排版技能处理文稿。'),progress={**event,'node':'format_manuscript','formatting_stage':event.get('stage',event.get('node',''))})
                result=format_manuscript(arguments['request'],arguments['source_run'],self.out,
                    provider=arguments.get('provider','offline'),progress=formatting_progress,**template_options(arguments))
            elif arguments.get('writing_job'):
                from .manuscript import write_paper
                def writing_progress(event):
                    with self.lock:
                        self.jobs[job_id].update(message=('写作单元 '+event['unit']+' · '+{'reused':'复用并重新核对','validated':'校验通过','repairing':'仅修复当前单元','blocked':'停止并保留已通过内容'}.get(event['status'],event['status'])) if event.get('unit') else '正在按idea与证据生成文稿。',progress={**event,'node':'paper_writing','writing_stage':event['stage']})
                result=write_paper(arguments['idea_id'],self.out,provider=arguments.get('provider','auto'),
                                   formats=arguments.get('formats',['latex','docx']),diagram_engine=arguments.get('diagram_engine','svg'),progress=writing_progress,
                                   formatting_request=arguments.get('request',''),**template_options(arguments))
            elif arguments.get("resume_reproduction"):
                from .reproduction import reproduce
                def reproduction_progress(event):
                    with self.lock:
                        self.jobs[job_id].update(message="正在按冻结方案执行复现阶段。",progress={"node":"paper_reproduction","reproduction_stage":event["stage"],"status":event["status"]})
                child=reproduce("",self.out,resume=arguments["resume_reproduction"],continue_execution=True,progress=reproduction_progress)
                result={"study_dir":child["study_dir"],"report":child["report"],"provider":child["provider"],
                        "status":child["status"],"scientific_status":child["scientific_status"],"stop_reason":child["stop_reason"],"reproduction":child}
            elif arguments.get("mode") == "agent":
                from .agent import run_agent
                def update_progress(event):
                    with self.lock:
                        self.jobs[job_id].update(message=f"{event['node']} · {event['status']}", progress=event)
                result = run_agent(arguments["question"], self.out, provider=arguments.get("provider", "auto"),
                                   sources=arguments["sources"], cases=arguments["cases"],
                                   network=arguments.get("network", True), paper_limit=arguments.get("paper_limit", 5),
                                   embedding=arguments.get("embedding", "fastembed"),
                                   max_actions=arguments["max_actions"], max_experiments=arguments["max_experiments"],
                                   progress=update_progress, intent_provider=arguments.get("intent_provider", "model"),
                                   research_state=arguments.get("research_state"), conversation=arguments.get("conversation", []), project_id=arguments.get("chat_id"),
                                   source_scope=arguments.get("source_scope","auto"),paired_spec=arguments.get("paired_spec"),
                                   mcp_config=self.mcp_config, mcp_servers=arguments.get("mcp_servers", []),
                                   paper_refs=arguments.get("paper_refs",[]), collection=arguments.get("collection","默认文库"),
                                   folder_id=arguments.get("folder_id"),
                                   reproduction_execute=arguments.get("reproduction_execute",True),idea_id=arguments.get('idea_id'),manuscript_run=arguments.get('manuscript_run'),plot_request=arguments.get('plot_request'),**template_options(arguments))
            else:
                from .research import investigate
                result = investigate(arguments["question"], arguments["sources"], arguments.get("provider", "offline"), self.out,
                                     cases=arguments["cases"], max_actions=arguments["max_actions"],
                                     max_experiments=arguments["max_experiments"], policy="adaptive")
            study = Path(result["study_dir"]).resolve()
            if not study.is_relative_to(self.out):
                raise ValueError("研究结果不在输出目录内。")
            artifacts = []
            from .paper_figures.web_api import artifacts_for
            child=result.get('figure') or {}
            listed=artifacts_for(result) if arguments.get('paper_figure_job') else [*artifacts_for(child),*[p for p in study.iterdir() if p.is_file()]] if child.get('policy') else sorted(study.rglob('*'))
            for path in listed:
                if path.is_file() and artifact_name(path.name):
                    relative = path.relative_to(self.out).as_posix()
                    artifact_path(self.out, relative)
                    artifacts.append({"name": path.relative_to(study).as_posix(),
                                      "url": "/artifacts/" + quote(relative, safe="/")})
            outputs=result.get('paths') or (result.get('formatting') or result.get('writing') or {}).get('paths') or {}
            final_urls=set()
            for value in outputs.values():
                if isinstance(value,str):
                    output_path=Path(value).resolve()
                    if output_path.is_relative_to(self.out):final_urls.add('/artifacts/'+quote(output_path.relative_to(self.out).as_posix(),safe='/'))
            # A failed first attempt must never become the primary download.
            artifacts.sort(key=lambda item:item['url'] not in final_urls)
            report = Path(result["report"]).resolve().relative_to(self.out).as_posix()
            report_text = Path(result["report"]).read_text(encoding="utf-8")
            answer = result['answer'] if arguments.get('paper_figure_job') else chat_answer(result, study, report_text)
            result["answer"] = answer
            manuscript=self.manuscript_for_message({'result':result,'artifacts':artifacts})
            if manuscript:
                result['manuscript_run']=Path(manuscript['run_dir']).relative_to(self.out).as_posix()
            if arguments.get("assistant_message_id"):
                history_result = {k: result[k] for k in ("status", "scientific_status", "execution_status","workflow_status", "goal_status", "decision", "evidence_funnel", "provider", "study_dir", "report", "stop_reason",'private_input','manuscript_run','project_tasks','project_id') if k in result}
                research_state = arguments.get("research_state") or {}
                if "project_memory" in research_state:
                    from .project_memory import dependencies
                    history_result["state_version"] = research_state["state_version"]
                    history_result["project_memory_reads"] = dependencies(research_state["project_memory"])
                formatted=result.get('formatting') or (result.get('writing') or {}).get('formatting') or (result if arguments.get('formatting_job') else None)
                if formatted:
                    history_result['formatting']={'study_dir':formatted.get('study_dir',str(study)),'status':formatted.get('status'),
                        'checks':{'status':(formatted.get('checks') or {}).get('status')},'human_review_required':True}
                if result.get("reproduction"):
                    r=result["reproduction"]
                    history_result["reproduction"]={"study_dir":r["study_dir"],"status":r["status"],"plan":{"status":r.get("plan",{}).get("status")}}
                self.chat_store.set_message(arguments["assistant_message_id"], answer, chat_id=arguments["chat_id"],
                                            result=history_result, artifacts=artifacts,
                                            report_url="/artifacts/" + quote(report, safe="/"), status='cancelled' if arguments.get('paper_figure_job') and result['status']=='cancelled' else 'completed')
            with self.lock:
                self.jobs[job_id].update(status='cancelled' if arguments.get('paper_figure_job') and result['status']=='cancelled' else 'completed', message=answer if arguments.get('paper_figure_job') else "已生成研究记录；实验是否执行及核验，以逐项证据和停止原因为准。",
                                        result=result, artifacts=artifacts,
                                        report_url="/artifacts/" + quote(report, safe="/"), finished=time.monotonic())
        except Exception as exc:
            if arguments.get("assistant_message_id"):
                self.chat_store.set_message(arguments["assistant_message_id"], f"研究未完成：{type(exc).__name__}: {exc}",
                                            chat_id=arguments["chat_id"], status="failed")
            with self.lock:
                self.jobs[job_id].update(status="failed", message=f"研究未完成：{type(exc).__name__}: {exc}",
                                        finished=time.monotonic())

    def job_snapshot(self, job_id):
        with self.lock:
            job = copy.deepcopy(self.jobs.get(job_id))
        if job is not None:
            job["elapsed_seconds"] = (job.get("finished") or time.monotonic()) - job["started"]
            job.pop("started", None)
            job.pop("finished", None)
        else:
            with self.conversation.mem.db() as db:r=db.execute("SELECT id,chat,sid,status,progress FROM cm_task WHERE id=?",(job_id,)).fetchone()
            if r:
                status={"paused":"running","pause_requested":"running","cancel_requested":"running","partial":"completed","interrupted":"failed"}.get(r["status"],r["status"])
                return dict(id=r["id"],chat_id=r["chat"],session_id=r["sid"],status=status,task_status=r["status"],message=r["progress"])
        return job



def create_app(root=None, out=None, *, workbench=None, **options):
    """ASGI factory, also importable by uvicorn reproproof.web:create_app --factory."""
    from .api.app import create_app as factory
    return factory(root, out, workbench=workbench, **options)


class WorkbenchServer(Workbench):
    """Embeddable Uvicorn host retaining the synchronous lifecycle used by existing callers."""

    def __init__(self, root, out, port=8765, *, auth_required=True):
        self.auth_required = auth_required
        super().__init__(root, out)
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            self._listener.bind(("127.0.0.1", port))
            self._listener.listen(128)
        except BaseException:
            self._listener.close()
            self.close()
            raise
        self.server_address = self._listener.getsockname()
        self.server_port = self.server_address[1]
        self._stop_requested = threading.Event()
        self._stopped = threading.Event()
        self._serving_thread = None
        self._uvicorn = None

    def serve_forever(self):
        import uvicorn
        self._serving_thread = threading.current_thread()
        try:
            config = uvicorn.Config(
                create_app(workbench=self, auth_required=self.auth_required), host=self.server_address[0], port=self.server_port,
                access_log=False, log_level="warning", proxy_headers=False, ws="none", lifespan="on",
            )
            self._uvicorn = uvicorn.Server(config)
            if not self._stop_requested.is_set():
                self._uvicorn.run(sockets=[self._listener])
        finally:
            self._stopped.set()

    def shutdown(self):
        self._stop_requested.set()
        if self._uvicorn is not None:
            self._uvicorn.should_exit = True
        if self._serving_thread is not None and self._serving_thread is not threading.current_thread():
            self._stopped.wait()

    def server_close(self):
        self.shutdown()
        self._listener.close()
        self.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.server_close()

def serve(root: Path, out: Path, port: int = 8765):
    """Run the authenticated application; per-user workspaces initialize on demand."""
    import uvicorn
    uvicorn.run(create_app(root, out), host="127.0.0.1", port=port,
                proxy_headers=False, ws="none")
