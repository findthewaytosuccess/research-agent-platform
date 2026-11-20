"""Loopback research UI with explicit model and public-literature controls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import asyncio
import base64
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path
import threading
import time
from urllib.parse import quote, unquote, urlsplit, parse_qs
import uuid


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
    labels={"review":"资料取证","experiment":"实验核验","report":"研究报告"}
    if len(tasks)>2:
        lines=["**研究任务进度**"]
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
        labels = {"arxiv": "arXiv", "europepmc": "Europe PMC", "crossref": "Crossref", "openalex": "OpenAlex"}
        reasons = {"rate_limited": "限流", "connection_error": "连接中断或超时", "auth_required": "需要认证",
                   "access_denied": "访问受限", "invalid_response": "返回数据异常"}
        unavailable = [labels[s["provider"]] + "（" + reasons.get(s["status"], "请求失败") + "）"
                       for s in result.get("search_providers", []) if s.get("provider") in labels and s.get("status") not in {"ok", "no_results"}]
        notice = "本轮未能检索的来源：" + "、".join(unavailable) + "。" if unavailable else ""
        if not records:
            return "\n".join(filter(None, [result.get("stop_reason") or "本轮未取得可入库的文献。", notice]))
        full = sum(p.get("access_level") == "fulltext" for p in records)
        lines = [f"已整理文献到 **{org.get('collection','文库')}**。本轮归档 {len(records)} 篇，已有全文 {full} 篇，待补全文 {len(records) - full} 篇。", ""]
        levels = {"fulltext": "全文", "abstract": "摘要", "metadata": "题录"}
        lines.extend(f"- {p['title']} · {levels.get(p.get('access_level'), '待核对')}" for p in records[:12])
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
                    references = []
                    for ev in item["evidence"]:
                        hit = hits.get(ev["chunk_id"], {})
                        if hit.get("url"):
                            link = f"[{hit['title']}]({hit['url']})"
                            if link not in references:
                                references.append(link)
                    lines += ["- " + item["statement"] + (" " + "、".join(references) if references else "")]
                lines += [""]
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


class WorkbenchServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, root, out, port=8765):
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
        from .chat_store import ChatStore
        self.out.mkdir(parents=True, exist_ok=True)
        self.chat_store = ChatStore(self.out / "chat-history.sqlite")
        from .chat_uploads import ChatUploads
        self.uploads=ChatUploads(self.out/"private-uploads")
        # Persist privacy before private titles/questions enter chat history.
        # A failed export or process restart must not erase this boundary.
        with closing(sqlite3.connect(self.chat_store.path,timeout=20)) as db, db:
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
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="research")
        super().__init__(("127.0.0.1", port), Handler)

    def server_close(self):
        super().server_close()
        self.closing.set()
        self.executor.shutdown(wait=True)

    def mark_private_chat(self,chat_id):
        with closing(sqlite3.connect(self.chat_store.path,timeout=20)) as db, db:
            db.execute("INSERT OR IGNORE INTO chat_privacy(chat_id,private_input) VALUES(?,1)",(chat_id,))

    def chat_is_private(self,chat_id):
        with closing(sqlite3.connect(self.chat_store.path,timeout=20)) as db:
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
                history_result = {k: result[k] for k in ("status", "scientific_status", "provider", "study_dir", "report", "stop_reason",'private_input','manuscript_run','project_tasks','project_id') if k in result}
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
                status={"paused":"running","pause_requested":"running","cancel_requested":"running","partial":"completed","interrupted":"failed","cancelled":"failed"}.get(r["status"],r["status"])
                return dict(id=r["id"],chat_id=r["chat"],session_id=r["sid"],status=status,task_status=r["status"],message=r["progress"])
        return job


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def send_content(self, code, content, content_type="application/json; charset=utf-8", *, attachment=None):
        if isinstance(content, (dict, list)):
            content = json.dumps(content, ensure_ascii=False)
        body = content if isinstance(content,bytes) else content.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        if attachment:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(attachment, safe=""))
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        policy="sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'" if self.path.startswith("/artifacts/") else "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'; connect-src 'self'"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(body)

    def stream_turn(self, value):
        from .chat_stream import bound, turn_events

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        connected = True

        def emit(kind, **fields):
            nonlocal connected
            if connected:
                try:
                    self.wfile.write((json.dumps(dict(event=kind, **fields)) + "\n").encode())
                    self.wfile.flush()
                except OSError:
                    connected = False

        emit("start", request_id=value["request_id"])
        try:
            with bound(turn_events, emit):
                receipt = self.server.conversation.turn(value)
            emit("done", receipt=receipt)
        except ValueError as exc:
            emit("error", error=str(exc)[:240])
        except Exception:
            emit("error", error="本轮未能完成，请重试。")

    def valid_host(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def do_GET(self):
        if not self.valid_host():
            return self.send_content(403, {"error": "仅允许本机工作台地址。"})
        route = urlsplit(self.path).path
        if route.startswith("/api/conversations/"):
            parts=route.strip("/").split("/")
            if len(parts)!=4 or not re.fullmatch("[a-f0-9]{32}",parts[2]) or not self.server.chat_store.get(parts[2]):return self.send_content(404,{"error":"会话不存在"})
            chat=parts[2];query=parse_qs(urlsplit(self.path).query)
            if parts[3]=="state":return self.send_content(200,self.server.conversation.state(chat))
            if parts[3]=="trace":return self.send_content(200,{"events":self.server.conversation.mem.events(chat,owner=query.get("run",[None])[0])})
            if parts[3]=="recall":return self.send_content(200,{"matches":self.server.conversation.mem.recall(chat,query.get("q",[""])[0],mid=query.get("message",[None])[0],since=query.get("since",[None])[0],until=query.get("until",[None])[0],task=query.get("task",[None])[0])})
            return self.send_content(404,{"error":"未知会话端点"})
        if route == "/research-capabilities":
            return self.send_content(200,(Path(__file__).parent/"static/capabilities.html").read_text(encoding="utf8"),"text/html; charset=utf-8")
        if route == "/api/research-capabilities":
            from .harness.manage import manage
            return self.send_content(200,manage(self.server.out,{}))
        if route == "/deep-research" or route.startswith("/api/deep/"):
            from .analyst.entry import get
            return get(self,route)
        if route == "/":
            return self.send_content(200, (STATIC_DIR / "index.html").read_text(encoding="utf-8"), "text/html; charset=utf-8")
        if route in {"/static/app.js", "/static/app.css", "/static/paired_form.js"}:
            path = STATIC_DIR / route.rsplit("/", 1)[1]
            kind = "application/javascript" if path.suffix == ".js" else "text/css"
            return self.send_content(200, path.read_text(encoding="utf-8"), kind + "; charset=utf-8")
        if route == "/api/chats":
            return self.send_content(200, {"chats": self.server.chat_store.list()})
        if route=="/api/uploads":
            chat=parse_qs(urlsplit(self.path).query).get("chat_id",[""])[0]
            try:
                if not self.server.chat_store.get(chat): raise ValueError()
                return self.send_content(200,{"uploads":self.server.uploads.list(chat)})
            except ValueError:
                return self.send_content(400,{"error":"会话不存在。"})
        if route=='/api/templates':
            from .template_registry import list_templates
            return self.send_content(200,{'templates':list_templates()})
        if route=='/api/manuscripts':
            from .manuscript_sources import list_manuscripts
            return self.send_content(200,{'manuscripts':list_manuscripts(self.server.out)})
        if route=='/api/skills':
            from .skill_runtime import list_skills
            return self.send_content(200,{'skills':list_skills()})
        if route=='/api/tools':
            from .authoring_runtime import tools_inventory
            return self.send_content(200,tools_inventory())
        if route=='/api/ideas':
            q=parse_qs(urlsplit(self.path).query).get('q',[''])[0]
            return self.send_content(200,{'ideas':self.server.ideas.list(query=q)})
        if route.startswith('/api/ideas/'):
            try:
                idea=self.server.ideas.get(route.removeprefix('/api/ideas/'))
                return self.send_content(200 if idea else 404,idea or {'error':'idea不存在。'})
            except ValueError as exc:return self.send_content(400,{'error':str(exc)})
        if route=='/api/evidence-runs':
            patterns=('*/receipt.json','study-*/checks/*/receipt.json','agent-*/experiment/checks/*/receipt.json',
                      'agent-*/reproduction-*/experiments/*/receipt.json','reproduction-*/experiments/*/receipt.json',
                      '*/study-*/checks/*/receipt.json','*/agent-*/experiment/checks/*/receipt.json',
                      '*/reproduction-*/experiments/*/receipt.json','demo-v2-*/studies/study-*/checks/*/receipt.json')
            receipts=set()
            for pattern in patterns:receipts.update(self.server.out.glob(pattern))
            rows=[]
            for receipt in sorted(receipts,key=lambda p:p.stat().st_mtime,reverse=True)[:40]:
                try:
                    if not receipt.resolve().is_relative_to(self.server.out) or any(part.startswith('clean-validation-') or part=='verified_examples' for part in receipt.relative_to(self.server.out).parts):continue
                    manifest_path=receipt.with_name('manifest.json')
                    if not manifest_path.is_file():continue
                    data=json.loads(receipt.read_text(encoding='utf-8'));manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
                    protocol=json.loads(receipt.with_name('protocol.json').read_text(encoding='utf-8'))
                    if not all(isinstance(v,dict) for v in (data,manifest,protocol)) or data.get('run_id')!=receipt.parent.name or manifest.get('format')!=1:continue
                    if manifest.get('recipe_id'):
                        if manifest.get('recipe_id')!=data.get('recipe_id') or manifest.get('recipe_id')!=protocol.get('recipe_id') or not isinstance(manifest.get('files'),dict):continue
                    elif manifest.get('run_id')!=data.get('run_id') or not isinstance(manifest.get('sha256'),dict):continue
                    rows.append({'path':str(receipt.parent),'title':protocol.get('title') or protocol.get('scope') or protocol.get('id') or receipt.parent.name,
                                 'status':data.get('status'),'note':'写作前将重新独立核验'})
                except (OSError,ValueError):continue
            return self.send_content(200,{'runs':rows})
        if route == "/api/library":
            try:
                query=parse_qs(urlsplit(self.path).query)
                papers=self.server.library.list(collection=query.get("collection",[None])[0] or None,query=query.get("q",[""])[0])
                from .paper_access import build_access_options
                for paper in papers:
                    if not paper.get("access_options") and paper.get("metadata_origin") == "publication_metadata":
                        paper["access_options"] = build_access_options(paper, paper.get("oa_locations", []))
                collections=sorted({c for p in self.server.library.list() for c in p.get("collections",[])})
                return self.send_content(200,{"papers":papers,"collections":collections})
            except ValueError as exc:
                return self.send_content(400,{"error":str(exc)})
        if route.startswith("/api/library/fulltext/"):
            try:
                title, suffix, data = self.server.library.download_fulltext(route.rsplit("/", 1)[-1])
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title)[:120].strip(" .") or "paper"
                return self.send_content(200, data, "application/pdf" if suffix == "pdf" else "text/plain; charset=utf-8",
                                         attachment=name + "." + suffix)
            except (ValueError, OSError) as exc:
                return self.send_content(404, {"error": str(exc)})
        if route.startswith("/api/chats/"):
            try:
                chat = self.server.chat_store.get(route.removeprefix("/api/chats/"))
                for message in (chat or {}).get('messages',[]):
                    if message.get('role')=='assistant' and message.get('result'):
                        manuscript=self.server.manuscript_for_message(message)
                        if manuscript:message['result']['manuscript_run']=Path(manuscript['run_dir']).relative_to(self.server.out).as_posix()
                return self.send_content(200 if chat else 404, chat or {"error": "会话不存在。"})
            except ValueError:
                return self.send_content(400, {"error": "会话ID无效。"})
        if route == "/api/mcp":
            from .mcp_client import MCPHub, load_config
            try:
                hub = MCPHub(self.server.mcp_config, self.server.root)
                config = load_config(self.server.mcp_config, self.server.root)
                return self.send_content(200, {**hub.describe(), "configured": bool(config["servers"]), "config": config})
            except ValueError as exc:
                return self.send_content(400, {"error": str(exc)})
        if route == "/api/catalog":
            from .jev import available as jev_available
            from .papers import PROVIDERS
            return self.send_content(200, {"sources": [{"path": p} for p in self.server.sources],
                                           "cases": [{"path": p} for p in self.server.cases],
                                           "resource_search": {
                                               "academic_providers": list(PROVIDERS),
                                               "web_search_configured": bool(os.getenv("BRAVE_SEARCH_API_KEY", "").strip()),
                                               "openalex_key_configured": bool(os.getenv("OPENALEX_API_KEY", "").strip()),
                                               "unpaywall_configured": bool(os.getenv("UNPAYWALL_EMAIL", "").strip()),
                                               "institutional_access": "manual_handoff"},
                                           "jev_available": jev_available(), "deepseek_available": bool(os.getenv("DEEPSEEK_API_KEY", "").strip() or os.getenv("DEEPSEEK_APIKEY", "").strip())})
        if route.startswith("/api/jobs/"):
            job = self.server.job_snapshot(route.removeprefix("/api/jobs/"))
            return self.send_content(200 if job else 404, job or {"error": "任务不存在。"})
        if route.startswith("/artifacts/"):
            try:
                path = artifact_path(self.server.out, unquote(route.removeprefix("/artifacts/")))
                if path.stat().st_size > (12 if path.suffix==".pdf" else 4) * 1024 * 1024:
                    raise ValueError("证据超过网页展示上限，请使用本地文件查看。")
                kinds={".png":"image/png",".svg":"image/svg+xml",".pdf":"application/pdf",".html":"text/html; charset=utf-8",".bib":"application/x-bibtex; charset=utf-8",".csv":"text/csv; charset=utf-8",
                       '.drawio':'application/xml; charset=utf-8','.py':'text/plain; charset=utf-8','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.pptx':'application/vnd.openxmlformats-officedocument.presentationml.presentation','.tex':'application/x-tex; charset=utf-8','.vsdx':'application/vnd.ms-visio.drawing','.zip':'application/zip'}
                if path.suffix in kinds:
                    return self.send_content(200,path.read_bytes(),kinds[path.suffix])
                if parse_qs(urlsplit(self.path).query).get("download")==["1"]:
                    return self.send_content(200,path.read_bytes(),"application/json; charset=utf-8" if path.suffix==".json" else "text/plain; charset=utf-8")
                body = path.read_text(encoding="utf-8-sig")
                escaped = artifact_body_html(body,path,self.server.out) if path.suffix=='.md' else html.escape(body)
                title = html.escape(path.name)
                page = f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{title}</title><style>body{{font:15px/1.7 system-ui;margin:24px;color:#20323d}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}}</style><h1>{title}</h1><pre>{escaped}</pre></html>'
                return self.send_content(200, page, "text/html; charset=utf-8")
            except (ValueError, OSError):
                return self.send_content(404, {"error": "证据不可读取。"})
        self.send_content(404, {"error": "页面不存在。"})

    def management_post(self, route, value):
        if route == "/api/research-capabilities":
            from .harness.manage import manage
            try:
                if isinstance(value,dict) and value.get("op")=="pause":
                    with self.server.lock:
                        for job in self.server.jobs.values():
                            if job.get("session_id")==value.get("session") and job.get("status")=="queued":
                                job.update(cancel_requested=True,message="等待取消")
                                return self.send_content(200,{"status":"cancel_requested"})
                return self.send_content(200,manage(self.server.out,value))
            except (ValueError,OSError,TypeError,KeyError,subprocess.TimeoutExpired) as exc:
                return self.send_content(400,{"error":str(exc)[:300]})
        if route=="/api/conversation-study":
            from .conversation_binding import submit
            return self.send_content(202,submit(self.server.conversation,value))
        if route == "/api/deep/jobs":
            from .analyst.entry import post
            return post(self,value)
        if not isinstance(value, dict):
            raise ValueError("请求必须为JSON对象。")
        if route in {'/api/figures/jobs','/api/figures/cancel'}:
            from .paper_figures.web_api import post
            return post(self,route,value)
        if route == "/api/chats":
            if set(value) - {"title"}:
                raise ValueError("未知会话参数。")
            return self.send_content(201, self.server.chat_store.create(value.get("title", "新研究")))
        if route=="/api/uploads":
            if set(value)!={"chat_id","name","content"} or not self.server.chat_store.get(value["chat_id"]):
                raise ValueError("请在当前会话中上传附件。")
            record=self.server.uploads.put(value["chat_id"],value["name"],value["content"])
            return self.send_content(201,record)
        if route=='/api/ideas/create':
            return self.send_content(201,self.server.ideas.create(value))
        if route=='/api/ideas/update':
            if 'idea_id' not in value:raise ValueError('需要idea_id。')
            return self.send_content(200,self.server.ideas.update(value['idea_id'],{k:v for k,v in value.items() if k!='idea_id'}))
        if route=='/api/formatting/jobs':
            template_options(value)
            if set(value)-{'request','source_run','provider','chat_id','template_id','template_stage','submission_id'} or not isinstance(value.get('request'),str) or not 1<=len(value['request'].strip())<=1600:
                raise ValueError('请填写排版要求并选择已登记文稿。')
            source=self.server.resolve_manuscript_id(value.get('source_run'))
            provider=value.get('provider','auto')
            if provider not in {'auto','offline','local','deepseek'}:raise ValueError('排版模型无效。')
            private=bool(source.get('private_input',True))
            if private and provider=='deepseek':raise ValueError('此文稿未授权远程模型，请使用本地或离线模式。')
            if private and provider=='auto':provider='offline'
            chat_id=value.get('chat_id')
            if chat_id and not self.server.chat_store.get(chat_id):raise ValueError('会话不存在。')
            with self.server.lock:
                if any(j['status'] in {'queued','running'} for j in self.server.jobs.values()):
                    return self.send_content(409,{'error':'请等待当前任务完成后再调整排版。'})
                chat_id=chat_id or self.server.chat_store.create('论文排版 · '+source['manuscript']['title'][:45])['id']
                if private or provider=='local':self.server.mark_private_chat(chat_id)
                job_id=uuid.uuid4().hex
                self.server.chat_store.append(chat_id,'user',value['request'])
                message=self.server.chat_store.append(chat_id,'assistant','',job_id=job_id,status='pending')
                self.server.jobs[job_id]={'id':job_id,'chat_id':chat_id,'status':'queued','message':'等待读取排版技能…','started':time.monotonic()}
            arguments={'request':value['request'],'source_run':source['run_dir'],'provider':provider,
                'formatting_job':True,'chat_id':chat_id,'assistant_message_id':message['id'],**template_options(value)}
            self.server.executor.submit(self.server.execute_job,job_id,arguments)
            return self.send_content(202,{'id':job_id,'status':'queued','chat_id':chat_id})
        if route=='/api/writing/jobs':
            template_options(value)
            if set(value)-{'idea_id','provider','formats','diagram_engine','chat_id','request','template_id','template_stage','submission_id'} or not value.get('idea_id'):
                raise ValueError('写作参数无效。')
            if not isinstance(value.get('request',''),str) or len(value.get('request',''))>1600:raise ValueError('排版要求过长。')
            idea=self.server.ideas.get(value['idea_id'])
            if not idea:raise ValueError('idea不存在。')
            provider=value.get('provider','auto');formats=value.get('formats',['latex','docx']);engine=value.get('diagram_engine','svg')
            if provider not in {'auto','offline','deepseek','local'} or not isinstance(formats,list) or not formats or set(formats)-{'latex','docx'} or engine not in {'svg','visio','none'}:
                raise ValueError('写作模型、格式或绘图工具无效。')
            if provider=='deepseek' and not idea['allow_remote']:raise ValueError('此idea尚未授权远程模型。')
            with self.server.lock:
                if any(j['status'] in {'queued','running'} for j in self.server.jobs.values()):
                    return self.send_content(409,{'error':'请等待当前研究完成后再开始写作。'})
                chat_id=value.get('chat_id') or self.server.chat_store.create(idea['title'][:60])['id']
                if not self.server.chat_store.get(chat_id):raise ValueError('会话不存在。')
                if not idea['allow_remote'] or provider=='local':self.server.mark_private_chat(chat_id)
                job_id=uuid.uuid4().hex
                self.server.chat_store.append(chat_id,'user','根据idea撰写论文：'+idea['title'])
                message=self.server.chat_store.append(chat_id,'assistant','',job_id=job_id,status='pending')
                self.server.jobs[job_id]={'id':job_id,'chat_id':chat_id,'status':'queued','message':'等待写作…','started':time.monotonic()}
            arguments={**value,'writing_job':True,'chat_id':chat_id,'assistant_message_id':message['id']}
            self.server.executor.submit(self.server.execute_job,job_id,arguments)
            return self.send_content(202,{'id':job_id,'status':'queued','chat_id':chat_id})
        if route in {'/api/figures/plot','/api/figures/diagram'}:
            from .figures import create_plot,create_diagram
            if set(value)-{'spec','engine'} or not isinstance(value.get('spec'),dict):raise ValueError('需要声明式图形spec。')
            if route.endswith('/plot') and (value['spec'].get('kind') in {'statistical','method'} or 'panels' in value['spec']):
                from .paper_figures.web_api import post
                return post(self,'/api/figures/jobs',{'spec':value['spec']})
            if 'csv_path' in value['spec'] and not Path(value['spec']['csv_path']).resolve().is_relative_to(self.server.out):
                raise ValueError('网页绘图只读取当前工作区已保存的CSV。')
            result=create_plot(value['spec'],self.server.out/'figures') if route.endswith('/plot') else create_diagram(value['spec'],self.server.out/'figures',value.get('engine','svg'))
            return self.send_content(200,result)
        if route == "/api/library/attach-pdf":
            if set(value) != {"paper_id", "content"} or not isinstance(value["content"], str):
                raise ValueError("请选择一条文献和一个 PDF。")
            try:
                raw = base64.b64decode(value["content"], validate=True)
            except ValueError as exc:
                raise ValueError("PDF 上传内容无效。") from exc
            record = self.server.library.attach_pdf(value["paper_id"], raw)
            return self.send_content(200, {"paper_id": record["id"], "access_level": record["access_level"]})
        if route == "/api/library/save-research":
            if set(value) != {"chat_id", "job_id", "collection"} or not isinstance(value["job_id"], str) or not value["job_id"]:
                raise ValueError("请选择已完成的文献检索。")
            chat = self.server.chat_store.get(value["chat_id"])
            message = next((m for m in (chat or {}).get("messages", [])
                            if m.get("job_id") == value["job_id"] and m["role"] == "assistant"
                            and m.get("status") == "completed"), {})
            link = next((a["url"] for a in message.get("artifacts", [])
                         if a["name"] == "documents.json" and a["url"].startswith("/artifacts/")), None)
            if not link:
                raise ValueError("本轮没有可归档的文献检索结果。")
            from .library import MAX_BATCH_BYTES
            source = artifact_path(self.server.out, unquote(link.removeprefix("/artifacts/")))
            if source.name != "documents.json" or source.stat().st_size > MAX_BATCH_BYTES:
                raise ValueError("文献记录超出单次归档上限。")
            documents = json.loads(source.read_text(encoding="utf-8"))
            from .papers import PROVIDERS
            papers = [p for p in documents if p.get("provider") in PROVIDERS]
            if not papers:
                raise ValueError("本轮只有本地资料，没有在线检索的论文。")
            result = self.server.library.ingest(papers, value["collection"])
            return self.send_content(200, {key: result[key] for key in ("added", "updated", "unchanged", "collection")})
        if route=="/api/library/update":
            if "paper_id" not in value or set(value)-{"paper_id","tags","reading_status","notes","collection"}:
                raise ValueError("文献更新字段无效。")
            return self.send_content(200,self.server.library.update(value["paper_id"],**{k:v for k,v in value.items() if k!="paper_id"}))
        if route=="/api/library/export":
            if set(value)-{"collection"}:
                raise ValueError("文献导出字段无效。")
            result=self.server.library.export(self.server.out,value.get("collection") or None)
            exports=[{"name":Path(result[k]).name,"url":"/artifacts/"+quote(Path(result[k]).relative_to(self.server.out).as_posix(),safe="/")+"?download=1"} for k in ("bibtex","markdown","csv","json")]
            return self.send_content(200,{"exports":exports,"count":result["count"]})
        if route=="/api/reproduction/continue":
            if set(value)-{"study_dir","chat_id"} or not isinstance(value.get("study_dir"),str):
                raise ValueError("需要已有复现方案目录。")
            folder=Path(value["study_dir"]).resolve()
            if not folder.is_relative_to(self.server.out) or not (folder/"reproduction-request.json").is_file():
                raise ValueError("复现方案不属于当前工作区。")
            with self.server.lock:
                if any(j["status"] in {"queued","running"} for j in self.server.jobs.values()):
                    return self.send_content(409,{"error":"请等待当前研究完成后再继续方案。"})
                chat_id=value.get("chat_id") or self.server.chat_store.create("继续论文复现")["id"]
                if not self.server.chat_store.get(chat_id):
                    raise ValueError("会话不存在。")
                job_id=uuid.uuid4().hex
                self.server.chat_store.append(chat_id,"user","按已冻结方案执行复现")
                message=self.server.chat_store.append(chat_id,"assistant","",job_id=job_id,status="pending")
                self.server.jobs[job_id]={"id":job_id,"chat_id":chat_id,"status":"queued","message":"正在核对冻结方案…","started":time.monotonic()}
                arguments={"resume_reproduction":str(folder),"chat_id":chat_id,"assistant_message_id":message["id"]}
            self.server.executor.submit(self.server.execute_job,job_id,arguments)
            return self.send_content(202,{"id":job_id,"status":"queued","chat_id":chat_id})
        from .mcp_client import MCPHub, load_config, write_config
        path, root = self.server.mcp_config, self.server.root
        if route == "/api/mcp/config":
            if set(value) != {"config"}:
                raise ValueError("需要完整MCP配置。")
            with self.server.lock:
                config = write_config(path, value["config"], root)
            return self.send_content(200, {"config": config, **MCPHub(path, root).describe()})
        if route == "/api/mcp/demo":
            if value:
                raise ValueError("示范服务器不接受额外参数。")
            with self.server.lock:
                config = load_config(path, root)
                config["servers"].setdefault("research-demo", {"transport": "stdio", "command": "{python}",
                    "args": ["-m", "reproproof.mcp_demo_server"], "cwd": "{root}", "env": {}, "enabled": True,
                    "allowed_tools": ["mean", "echo"], "auto_tools": ["mean"], "timeout_seconds": 20})
                config = write_config(path, config, root)
            return self.send_content(200, {"config": config, **MCPHub(path, root).describe()})
        hub = MCPHub(path, root)
        if route == "/api/mcp/inspect" and set(value) == {"server"}:
            result = asyncio.run(hub.inspect(value["server"]))
        elif route == "/api/mcp/call" and set(value) == {"server", "tool", "arguments"}:
            result = asyncio.run(hub.call_tool(value["server"], value["tool"], value["arguments"], automatic=False))
            folder = self.server.out / ("mcp-manual-" + uuid.uuid4().hex)
            folder.mkdir()
            (folder / "mcp-results.json").write_text(json.dumps({"server": value["server"], "tool": value["tool"], "arguments": value["arguments"], "result": result, "verification_recomputed": False}, ensure_ascii=False, indent=2), encoding="utf-8")
        elif route == "/api/mcp/resource" and set(value) == {"server", "uri"}:
            result = asyncio.run(hub.read_resource(value["server"], value["uri"]))
        elif route == "/api/mcp/prompt" and set(value) <= {"server", "name", "arguments"} and {"server", "name"} <= set(value):
            result = asyncio.run(hub.get_prompt(value["server"], value["name"], value.get("arguments")))
        else:
            raise ValueError("MCP操作参数不匹配。")
        return self.send_content(200, result)

    def do_POST(self):
        # Drain a bounded request before replying, including rejected requests.
        # Closing a Windows socket with unread POST bytes can reset the
        # connection before the caller receives the intended 403/415 response.
        try:
            length = int(self.headers.get("Content-Length", "0"))
            upload=urlsplit(self.path).path in {"/api/uploads", "/api/library/attach-pdf"}
            if upload and (not self.valid_host() or self.headers.get("Origin")!="http://"+self.headers.get("Host","")):
                return self.send_content(403,{"error":"拒绝跨来源上传。"})
            if not 0 < length <= (16*1024*1024+8192 if upload else 131072):
                return self.send_content(413, {"error": "请求大小不合法。"})
            self.connection.settimeout(15)
            request_body = self.rfile.read(length)
        except (ValueError, OSError):
            return self.send_content(400, {"error": "请求读取失败。"})
        if not self.valid_host() or self.headers.get("Origin") != "http://" + self.headers.get("Host", ""):
            return self.send_content(403, {"error": "拒绝跨来源提交。请从本机工作台页面操作。"})
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
            return self.send_content(415, {"error": "仅接受 JSON 请求。"})
        route = urlsplit(self.path).path
        supported = {"/api/uploads","/api/jobs", "/api/chats", "/api/mcp/config", "/api/mcp/demo", "/api/mcp/inspect", "/api/mcp/call", "/api/mcp/resource", "/api/mcp/prompt", "/api/library/update", "/api/library/export", "/api/library/attach-pdf", "/api/library/save-research", "/api/reproduction/continue",
                     '/api/ideas/create','/api/ideas/update','/api/writing/jobs','/api/formatting/jobs','/api/figures/plot','/api/figures/diagram','/api/figures/jobs','/api/figures/cancel'}
        supported.update({"/api/deep/jobs","/api/research-capabilities"})
        supported.update({"/api/turns","/api/conversation-study"})
        if route not in supported:
            return self.send_content(404, {"error": "页面不存在。"})
        try:
            value = json.loads(request_body.decode("utf-8"))
            if route not in ("/api/jobs","/api/turns"):
                return self.management_post(route, value)
            required = {"question", "sources", "cases", "max_actions", "max_experiments"}
            optional = {'plot_request',"upload_ids","source_scope","paired_spec","mode", "provider", "network", "embedding", "paper_limit", "intent_provider", "chat_id", "mcp_servers", "paper_refs", "collection", "reproduction_execute",'idea_id','manuscript_run','template_id','template_stage','submission_id'}
            if route=="/api/turns":
                optional.update({"request_id","dataset","project_review","command","target","edit"})
                if not isinstance(value,dict) or not re.fullmatch("[0-9a-f]{32}",str(value.get("request_id",""))) or not re.fullmatch("[0-9a-f]{32}",str(value.get("chat_id",""))):return self.send_content(400,{"error":"无效的会话或回合标识"})
            if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
                raise ValueError("请求参数不完整或包含未支持字段。")
            if not isinstance(value["question"], str) or not 1 <= len(value["question"].strip()) <= (16000 if route=="/api/turns" else 1600):
                raise ValueError("请输入 1–1600 字符的科研问题。")
            for key, maximum in [("sources", 12), ("cases", 5)]:
                names = value[key]
                catalog = getattr(self.server, key)
                if not isinstance(names, list) or len(names) > maximum or any(not isinstance(n, str) or n not in catalog for n in names):
                    raise ValueError("请从页面提供的资料和协议中选择。")
                value[key] = [catalog[n] for n in dict.fromkeys(names)]
            for name, minimum, maximum in [("max_actions", 1, 32), ("max_experiments", 0, 5)]:
                if type(value[name]) is not int or not minimum <= value[name] <= maximum:
                    raise ValueError("预算超出允许范围。")
            if value.get("mode", "legacy") not in {"legacy", "agent"} or value.get("provider", "offline") not in {"offline", "auto", "deepseek", "local"}:
                raise ValueError("不支持的研究模式或模型。")
            if value.get("intent_provider", "model") not in {"model", "auto", "jev", "offline"}:
                raise ValueError("不支持的意图识别器。")
            selected_idea=None
            if value.get('idea_id'):
                selected_idea=self.server.ideas.get(value['idea_id'])
                if not selected_idea:raise ValueError('idea不存在。')
                if not selected_idea['allow_remote'] and value.get('provider')=='deepseek':
                    raise ValueError('此idea尚未授权远程模型。')
            if value.get("embedding", "fastembed") not in {"lexical", "fastembed"} or type(value.get("network", True)) is not bool:
                raise ValueError("检索参数无效。")
            if type(value.get("paper_limit", 5)) is not int or not 1 <= value.get("paper_limit", 5) <= 8:
                raise ValueError("论文数量超出预算。")
            if value.get("source_scope","auto") not in {"auto","selected","expand"}:
                raise ValueError("来源范围无效。")
            spec=value.get("paired_spec")
            if spec is not None and (not isinstance(spec,dict) or set(spec)!={"claim","parameters"} or not all(isinstance(v,dict) for v in spec.values())):
                raise ValueError("配对协议需要两个对象 parameters 和 claim。")
            refs=value.get("paper_refs",[])
            if not isinstance(refs,list) or len(refs)>4 or any(not isinstance(r,str) or not 1<=len(r)<=1000 for r in refs):
                raise ValueError("论文标识无效。")
            # Browser requests use public identifiers or records already in this local library.

            if any(not (r.startswith(("arxiv:","doi:","library:","https://arxiv.org/","https://doi.org/")) or re.fullmatch(r"(?:\d{4}\.\d{4,5}(?:v\d+)?|10\.\d{4,9}/[-A-Za-z0-9._;()/:+]+)",r)) for r in refs):
                raise ValueError("网页请使用公开论文标识或已入库记录；本地路径由CLI显式提供。")
            from .paper_input import extract_references
            library_refs=[r for r in dict.fromkeys([*refs,*extract_references(value["question"])]) if r.startswith("library:")]
            library_private=False
            for ref in library_refs:
                rec=self.server.library.get(ref[8:])
                if not rec:raise ValueError("所选文库条目不存在。")
                library_private=library_private or not rec.get("public",False)
            if library_private:
                if value.get("provider")=="deepseek":
                    raise ValueError("私有文库条目请选择本地或离线模式。")
                if value.get("provider","auto")=="auto":value["provider"]="offline"
                value.update(network=False,intent_provider="offline",mcp_servers=[],embedding="lexical")
            if type(value.get("reproduction_execute",True)) is not bool or not isinstance(value.get("collection","默认文库"),str) or not 1<=len(value.get("collection","默认文库"))<=100:
                raise ValueError("复现或文库选项无效。")
            mcp_servers = value.get("mcp_servers", [])
            if not isinstance(mcp_servers, list) or len(mcp_servers) > 4 or any(not isinstance(n, str) for n in mcp_servers):
                raise ValueError("MCP服务器选择无效。")
            if mcp_servers:
                from .mcp_client import MCPHub
                known = {s["name"] for s in MCPHub(self.server.mcp_config, self.server.root).describe()["servers"] if s["enabled"]}
                if any(n not in known for n in mcp_servers):
                    raise ValueError("请选择已配置且启用的MCP服务器。")
            chat_id = value.get("chat_id")
            if chat_id and not self.server.chat_store.exists(chat_id):
                raise ValueError("会话不存在。")
            uploads=self.server.uploads.resolve(chat_id,value.get("upload_ids",[]))
            if len(value["sources"])+len(uploads)>12:raise ValueError("每轮最多选择 12 份材料。")
            if uploads:
                if value.get("mode")!="agent" or not chat_id:
                    raise ValueError("上传资料需使用本会话的智能体模式。")
                if value.get("provider")=="deepseek":
                    raise ValueError("私有附件请选择本地、离线或自动模式。")
                if value.get("provider","auto")=="auto":value["provider"]="offline"
                value.update(network=False,intent_provider="offline",mcp_servers=[],embedding="lexical")
                value["sources"]+=uploads
            selected_manuscript=None
            template_options(value)
            if value.get('manuscript_run'):
                if value.get('mode')!='agent':raise ValueError('论文排版需要智能体模式。')
                selected_manuscript=self.server.resolve_manuscript_id(value['manuscript_run'])
            elif value.get('mode')=='agent' and re.search(r'模板|排版|三线表|字体|字号|宋体|标题|表格|行距|页边距|版式|白底|居中|typograph|reformat|font|format.{0,12}(?:paper|manuscript)',value['question'],re.I):
                selected_manuscript=self.server.latest_chat_manuscript(chat_id)
            if selected_manuscript:
                value['manuscript_run']=selected_manuscript['run_dir']
                if selected_manuscript.get('private_input',True):
                    if value.get('provider')=='deepseek':raise ValueError('此文稿未授权远程模型，请选择本地或离线模式。')
                    if value.get('provider')=='auto':value['provider']='offline'
                    value.update(network=False,intent_provider='offline',mcp_servers=[])
            if value.get('plot_request') is not None:
                if not isinstance(value['plot_request'],dict) or not chat_id:raise ValueError('请在本会话提交绘图规格。')
                from .paper_figures.web_api import scoped_request
                value['plot_request']=scoped_request(self.server,value['plot_request'],chat_id,value.get('upload_ids',[]))
            if route=="/api/turns":
                private=library_private or uploads or value.get("provider")=="local" or selected_idea and not selected_idea["allow_remote"] or selected_manuscript and selected_manuscript.get("private_input",True)
                if value.get("dataset"):
                    from .harness.catalog import Catalog
                    meta=Catalog(self.server.out).datasets().get(value["dataset"])
                    if not meta:raise ValueError("未登记此实验表")
                    private=private or not meta["public"]
                if private:self.server.mark_private_chat(chat_id)
                if "application/x-ndjson" in self.headers.get("Accept", ""):
                    return self.stream_turn(value)
                result=self.server.conversation.turn(value)
                return self.send_content(200,result)
            with self.server.lock:
                active = sum(j["status"] in {"queued", "running"} for j in self.server.jobs.values())
                if active >= 2 or len(self.server.jobs) >= 100:
                    return self.send_content(429, {"error": "已有研究正在执行，或本次服务已达到 100 个任务上限。"})
                if chat_id and any(j.get("chat_id") == chat_id and j["status"] in {"queued", "running"} for j in self.server.jobs.values()):
                    return self.send_content(409, {"error": "该会话仍有研究正在运行。"})
                if not chat_id:
                    chat_id = self.server.chat_store.create(value["question"][:60])["id"]
                conversation = self.server.chat_store.history_to_context(chat_id)
                # Local-model history is not silently transmitted if a later turn switches remote.
                old = self.server.chat_store.get(chat_id)
                private_history=self.server.chat_is_private(chat_id) or any(m.get("result", {}).get("provider") == "local" or m.get('result',{}).get('private_input') for m in old["messages"])
                external_context = (value.get("provider") in {"deepseek", "auto"}
                                    or value.get('intent_provider') in {'jev','auto'}
                                    or value.get('network',True) or bool(mcp_servers))
                if external_context and private_history:
                    conversation = []
                if library_private or uploads or value.get('provider')=='local' or selected_idea and not selected_idea['allow_remote'] or selected_manuscript and selected_manuscript.get('private_input',True):
                    self.server.mark_private_chat(chat_id)
                job_id = uuid.uuid4().hex
                if not old["messages"] and old["title"] == "新研究":
                    self.server.chat_store.rename(chat_id, value["question"][:60])
                self.server.chat_store.append(chat_id, "user", value["question"])
                pending = self.server.chat_store.append(chat_id, "assistant", "", job_id=job_id, status="pending")
                value.update(chat_id=chat_id, assistant_message_id=pending["id"], conversation=conversation)
                self.server.jobs[job_id] = {"id": job_id, "status": "queued", "chat_id": chat_id, "message": "等待开始研究。", "started": time.monotonic()}
            self.server.executor.submit(self.server.execute_job, job_id, value)
            self.send_content(202, {"id": job_id, "status": "queued", "chat_id": chat_id})
        except (ValueError, TypeError, UnicodeError) as exc:
            # MCP client errors omit credentials/remote bodies; other validators use bounded messages.
            explicit_error=route.startswith(('/api/mcp/','/api/formatting/','/api/uploads','/api/library/')) or '附件' in str(exc) or '文稿' in str(exc)
            self.send_content(400, {"error": str(exc) if explicit_error else "请求参数无效；请检查问题、资料、候选协议和预算。"})


def serve(root: Path, out: Path, port: int = 8765):
    """Run until Ctrl+C; keys stay server-side and requests choose a provider."""
    with WorkbenchServer(root, out, port) as server:
        print(f"ReproProof 本地工作台：http://127.0.0.1:{server.server_address[1]}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
