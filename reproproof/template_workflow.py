"""Application task: select a pinned template, fill, compile/render, and audit."""
import json
from pathlib import Path
import re
import shutil
import time
import uuid
import zipfile
import unicodedata

from .template_registry import get_template,digest
from .manuscript_sources import resolve_manuscript
from .authoring_runtime import runtime_paths

ROOT=Path(__file__).resolve().parents[1]


def rendered_markers(manuscript,text):
    """Independent output check for numeric fractions, intervals and evidence IDs.

    This intentionally does not claim full semantic or visual equivalence.
    """
    content=json.dumps({'abstract':manuscript.get('abstract',''),'sections':manuscript.get('sections',[]),
                       'tables':manuscript.get('tables',[])},ensure_ascii=False)
    markers=set(re.findall(r'(?<![A-Za-z0-9])(?:E\d+|M\d+|\d+/\d+)(?![A-Za-z0-9])|\[\d+,\s*\d+\]',content))
    normalize=lambda s:re.sub(r'\s+','',unicodedata.normalize('NFKC',s))
    output=normalize(text)
    return {'scope':'fractions_intervals_evidence_and_machine_ids','checked':sorted(markers),
            'missing':[m for m in sorted(markers) if normalize(m) not in output]}

def run_template_task(request,source_run,out,*,template_id,stage='default',submission_id='',provider='offline',source_root=None,progress=None):
    from .formatting_agent import _call,_content,save
    from .skill_runtime import load_skill
    source=resolve_manuscript(source_run,source_root or out)
    if source['private_input'] and provider=='deepseek':raise ValueError('私有文稿未授权远程模型；模板填稿请使用offline/local。')
    p=get_template(template_id);dest=Path(out).resolve()/('formatting-'+uuid.uuid4().hex);dest.mkdir(parents=True)
    started=time.monotonic();trace=[];paths={};warnings=[];checks={};exports=dest/'exports'
    def event(name,status,**kw):
        v={'step':len(trace)+1,'stage':name,'status':status,'elapsed_seconds':round(time.monotonic()-started,3),**kw}
        trace.append(v);save(dest/'formatting-trace.json',trace)
        if progress:progress(v)
    def finish(status,answer):
        if status in {'completed','needs_review'}:
            retained=[p for s in source['manuscript'].get('sections',[]) for p in s.get('paragraphs',[])
                      if re.search(r'实验证据 E\d+',p)]
            if retained:answer+='\n\n原稿保留的核验结论（本轮仅转换版式）：\n\n'+'\n\n'.join(retained[:6])
        result={'study_dir':str(dest),'status':status,'scientific_status':'author_review_required','provider':'offline',
            'provider_requested':provider,'model_calls':[],'answer':answer,'stop_reason':answer,'paths':paths,
            'report':str(dest/'formatting-report.md'),'manuscript_run':str(dest),'source_run':source['run_dir'],
            'private_input':source['private_input'],'template_id':template_id,'template_stage':stage,
            'checks':checks,'warnings':warnings,'human_review_required':True,'automatic_visual_review':False,
            'skill':'research-paper-typography','submission_ready':False}
        event('report',status);save(dest/'formatting-result.json',result)
        (dest/'formatting-report.md').write_text('# 模板填稿记录\n\n'+answer+'\n\n'+ '\n'.join('- '+w for w in warnings)+'\n\n'+ '\n'.join('- '+k+': '+v for k,v in paths.items()),encoding='utf-8')
        return result
    try:
        event('select_template','completed',template=template_id)
        skill=load_skill();save(dest/'skill-snapshot.json',skill)
        stage=p['default_stage'] if stage=='default' else stage
        if re.search(r'匿名|anonymous|审稿',request,re.I):stage='review'
        elif re.search(r'终稿|署名稿|camera.ready',request,re.I):stage='final'
        save(dest/'formatting-plan.json',{'skill_id':skill['id'],'skill_sha256':skill['sha256'],'template_id':template_id,'stage':stage,
            'request':request,'precedence':'publisher_template_over_generic_typography','mode':'deterministic_template_adapter',
            'source_sha256':source['source_sha256'],'steps':['copy_original','map_content','compile_or_render','verify_template','report']})
        save(dest/'source-snapshot.json',{k:v for k,v in source.items() if k!='manuscript'})
        save(dest/'manuscript.json',source['manuscript'])
        runtime=runtime_paths();python=runtime.get('docx_python')
        if not python or not Path(python).is_file():return finish('blocked','缺少文档导出运行时，请配置REPROPROOF_DOCX_PYTHON。')
        event('export_manuscript','running')
        cmd=[python,'-m','reproproof.template_export','--input',str(dest/'manuscript.json'),'--out',str(exports),'--template',template_id,'--stage',stage,'--submission-id',submission_id,'--compile']
        done=_call(cmd,dest,'template-export',450)
        if done.returncode:return finish('blocked','模板导出失败，原稿保留，请查看template-export.stderr.log。')
        exported=json.loads(done.stdout);paths=exported['paths'];warnings=exported['warnings']
        save(dest/'template-origin.json',exported['template'])
        preserved=_content(source['manuscript'])==_content(json.loads((exports/'manuscript-source.json').read_text(encoding='utf-8')))
        save(dest/'source-validation.json',{'content_preserved':preserved,'source_sha256':source['source_sha256'],'template_only_change':True,
            'review_omissions':'authors and acknowledgement sections only; canonical content retained locally' if stage=='review' else None})
        if not preserved:return finish('blocked','导出映射改变了科研内容，停止交付。')
        event('export_manuscript',exported['compile_status'])
        if p['format']=='LaTeX' and exported['compile_status']!='compiled':
            checks={'status':'blocked','compile_status':exported['compile_status']}
            return finish('blocked','模板源码已生成，但实际PDF编译未成功；缺失依赖和错误保存在编译日志中。')
        if p['format']=='Word':
            required=('render_docx','office_python','poppler')
            if not all(runtime.get(k) and Path(runtime[k]).exists() for k in required):return finish('blocked','Word已生成，但页面渲染环境未就绪。')
            event('render_manuscript','running')
            done=_call([python,str(ROOT/'scripts/render_manuscript.py'),paths['docx'],'--out',str(dest/'word-review'),
                '--renderer',runtime['render_docx'],'--office-python',runtime['office_python'],'--poppler',runtime['poppler']],dest,'render',130)
            if done.returncode:return finish('blocked','Word模板填稿已生成，但渲染失败。')
            shutil.copyfile(dest/'word-review/manuscript.pdf',exports/'manuscript.pdf');paths['pdf']=str(exports/'manuscript.pdf')
            exported['pdf_origin']='Microsoft Word';exported['paths']=paths
            event('render_manuscript','completed')
        from pypdf import PdfReader
        from scripts.audit_paper_fonts import audit_pdf
        pdf=Path(paths['pdf']);reader=PdfReader(pdf);text='\n'.join(page.extract_text() or '' for page in reader.pages)
        fonts=audit_pdf(pdf);issues=[]
        if 'AUTHORERR' in text:issues.append('模板检测到缺失的作者信息，见PDF中的AUTHORERR提示。')
        markers=rendered_markers(source['manuscript'],text)
        if markers['missing']:issues.append('PDF文本中未找到部分原稿数值或证据标记：'+', '.join(markers['missing']))
        if not fonts['all_fonts_embedded']:issues.append('PDF存在未嵌入字体，需要作者检查。')
        if stage=='review':
            leaked=[a for a in source['manuscript'].get('authors',[]) if a and a.casefold() in text.casefold()]
            if leaked:issues.append('正文仍可能包含作者身份线索；未自动改写这些科研文本。')
        if p['format']=='Word' and not exported['template'].get('styles_preserved'):issues.append('Word样式结构发生变化，需检查。')
        if p['format']=='LaTeX':
            log=(exports/'latex-build-0.log').read_text(encoding='utf-8',errors='replace')
            if (exports/'manuscript.log').exists():log+='\n'+(exports/'manuscript.log').read_text(encoding='utf-8',errors='replace')
            if re.search(r'Missing character|Font Warning|font shapes.*not available',log):issues.append('编译日志存在字体警告。')
            if 'Overfull \\hbox' in log:issues.append('编译日志存在超出版心警告。')
        warnings+=issues
        checks={'status':'needs_review' if issues else 'passed','scope':'publisher_template_structure','pages':len(reader.pages),
            'content_preserved':preserved,'rendered_markers':markers,'pdf_fonts':fonts,'template_sha256':p['asset_sha256'],
            'manual_checks':['正文页数及特殊章节','单位与通讯作者','关键词与投稿号','匿名正文/自引/元数据','所有页面的实际视觉效果'],
            'submission_ready':False}
        save(dest/'layout-checks.json',checks);save(exports/'export-manifest.json',exported)
        with zipfile.ZipFile(exports/'manuscript-bundle.zip','w',zipfile.ZIP_DEFLATED) as bundle:
            for f in (exports/'upstream').rglob('*'):
                if f.is_file() and re.match(r'(?i)(license|copying|readme)',f.name):bundle.write(f,'licenses/'+f.relative_to(exports/'upstream').as_posix())
            for f in exports.rglob('*'):
                if not f.is_file() or 'upstream' in f.relative_to(exports).parts:continue
                if f.name in {'manuscript.docx','manuscript.tex','references.bib','template-origin.json','checklist.tex'} or f.suffix.lower() in {'.sty','.cls','.bst','.cfg','.clo','.def','.dtx','.ins'} or 'figures' in f.relative_to(exports).parts:
                    bundle.write(f,f.relative_to(exports).as_posix())
        paths['bundle']=str(exports/'manuscript-bundle.zip')
        event('verify_template',checks['status'])
        return finish('needs_review' if issues else 'completed',f"已使用 {p['venue']} 模板生成{p['format']}和PDF，保留科研内容与证据；原件和使用版本已记录。该结果是待作者审核的{'匿名' if stage=='review' else '署名'}草稿。"+(' 存在字体或版面检查项，请查看报告。' if issues else ''))
    except Exception as e:
        event('failure','failed',error=type(e).__name__+': '+str(e))
        return finish('blocked','模板流程未完成：'+str(e))
