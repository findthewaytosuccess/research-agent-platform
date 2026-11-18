"""Bounded, evidence-driven manuscript formatting with runtime project skills."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
TOOLS=('load_manuscript','font_preflight','regenerate_figures','export_manuscript','render_manuscript','verify_manuscript','repair_layout','reuse_verified_export','report')


def save(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def _environment():
    names=('SYSTEMROOT','WINDIR','COMSPEC','PATH','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA')
    env={k:os.environ[k] for k in names if k in os.environ}
    env.update(PYTHONUTF8='1',PYTHONIOENCODING='utf-8')
    for key,path in [('REPROPROOF_TECTONIC',ROOT/'.tools/tectonic/tectonic.exe'),('FONTCONFIG_FILE',ROOT/'.tools/tectonic/fonts.conf')]:
        chosen=Path(os.getenv(key) or path)
        if chosen.is_file():env[key]=str(chosen)
    return env


def _call(command,log_dir,label,timeout=160):
    log_dir.mkdir(parents=True,exist_ok=True)
    process=subprocess.run(command,cwd=ROOT,env=_environment(),capture_output=True,text=True,encoding='utf-8',
        timeout=timeout,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    (log_dir/(label+'.stdout.log')).write_text(process.stdout,encoding='utf-8')
    (log_dir/(label+'.stderr.log')).write_text(process.stderr,encoding='utf-8')
    return process


def _existing_export(run):
    candidates=[run,run/'exports',run/'polished',run/'final']
    candidates += list(run.glob('attempt-*/exports'))
    valid=[p for p in candidates if (p/'export-manifest.json').is_file() and (p/'manuscript.docx').is_file()]
    return max(valid,key=lambda p:(p/'export-manifest.json').stat().st_mtime) if valid else None


def _preview_for(exports):
    parent=exports.parent
    names=[f'{exports.name}-word-review',f'{exports.name}-review','word-review','layout-review']
    digest=hashlib.sha256((exports/'manuscript.docx').read_bytes()).hexdigest()
    for name in names:
        pdf=parent/name/'manuscript.pdf';manifest=parent/name/'render-manifest.json'
        if pdf.is_file() and manifest.is_file():
            try:
                m=json.loads(manifest.read_text(encoding='utf-8'))
                if m.get('input_docx_sha256')==digest and m.get('output_pdf_sha256')==hashlib.sha256(pdf.read_bytes()).hexdigest():return pdf
            except (OSError,ValueError):pass
    return None


def _same_source(manuscript,exports):
    from .manuscript_export import validate_manuscript
    snapshot=exports/'manuscript-source.json'
    if not snapshot.is_file():return False
    try:return validate_manuscript(manuscript)==validate_manuscript(json.loads(snapshot.read_text(encoding='utf-8')))
    except (ValueError,KeyError,TypeError):return False


def _content(manuscript):
    from .manuscript_export import validate_manuscript
    m=validate_manuscript(manuscript)
    for fig in m.get('figures',[]):fig.pop('path',None);fig.pop('max_height_inches',None)
    for equation in m.get('equations',[]):equation.pop('image_path',None)
    return m


def _check(exports,preview,profile,runtime,log_dir):
    target=log_dir/'layout-checks.json'
    cmd=[runtime['docx_python'],'-m','reproproof.layout_checks','--exports',str(exports),'--profile',profile,'--out',str(target)]
    if preview:cmd+=['--word-pdf',str(preview)]
    process=_call(cmd,log_dir,'check',60)
    if not target.is_file():raise RuntimeError('版式检查器未返回结果，请检查check.stderr.log。')
    return json.loads(target.read_text(encoding='utf-8'))


def _figures(manuscript,out,profile,source_root):
    """Regenerate only figures with a known declarative spec; never infer data."""
    from .figures import create_plot,create_diagram
    records=[]
    for figure in manuscript.get('figures',[]):
        parent=Path(figure['path']).parent
        spec_path=next((parent/name for name in ('figure.json','diagram.json') if (parent/name).is_file()),None)
        if not spec_path:
            records.append({'status':'retained','reason':'没有声明式图源，保留原图；图中文字需作者检查。','path':figure['path']});continue
        if not spec_path.resolve().is_relative_to(source_root) or spec_path.stat().st_size>1_000_000:
            raise ValueError('图稿spec超出允许范围。')
        spec=json.loads(spec_path.read_text(encoding='utf-8'))
        manifest_path=parent/('figure-manifest.json' if spec_path.name=='figure.json' else 'diagram-manifest.json')
        if manifest_path.is_file():
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            hashes=manifest.get('files',{})
            for artifact in (spec_path,Path(figure['path'])):
                expected=hashes.get(artifact.name)
                if isinstance(expected,str) and hashlib.sha256(artifact.read_bytes()).hexdigest()!=expected:
                    raise ValueError('图稿或数值spec与原始记录不符，停止重绘，保留原文稿。')
        if spec_path.name=='figure.json':
            # Stored plot records contain audit metadata as well as the frozen
            # series. Reuse the series, never reread an arbitrary CSV path.
            fields=('kind','title','x_label','y_label','x_tick_labels','series','source_note')
            result=create_plot({k:spec[k] for k in fields if k in spec},out,font_profile_name=profile)
        else:result=create_diagram(spec['spec'],out,engine=spec.get('engine_requested','svg'),font_profile_name=profile)
        if result.get('status')!='created' or not result.get('artifacts',{}).get('png'):
            records.append({'status':'retained','reason':'原生图稿无法重绘，保留原图；字体需检查。','result':result});continue
        figure['path']=result['artifacts']['png'];records.append(result)
    return records


def format_manuscript(request,source_run,out,*,provider='offline',progress=None,source_root=None,max_repairs=2,template_id=None,template_stage='default',submission_id=''):
    if not isinstance(request,str) or not 1<=len(request.strip())<=1600:raise ValueError('请输入明确的排版要求。')
    from .template_registry import select_template
    selected=select_template(request,template_id)
    if selected:
        from .template_workflow import run_template_task
        return run_template_task(request,source_run,out,template_id=selected,stage=template_stage,
            submission_id=submission_id,provider=provider,source_root=source_root,progress=progress)
    from .manuscript_sources import resolve_manuscript
    from .skill_runtime import load_skill,plan_typography
    from .authoring_runtime import runtime_paths
    from .typography import font_profile,font_preflight
    from .agent import resolve_provider
    if not isinstance(request,str) or not 1<=len(request.strip())<=1600:raise ValueError('请输入明确的排版要求。')
    if type(max_repairs) is not int or not 0<=max_repairs<=2:raise ValueError('修复次数必须在0至2次内。')
    out=Path(out).resolve();catalog=Path(source_root or out).resolve()
    source=resolve_manuscript(source_run,catalog)
    if source['private_input']:
        if provider=='auto':provider='offline'
        if provider=='deepseek':raise ValueError('该文稿未授权远程模型，请使用本地或离线模式。')
    provider=resolve_provider(provider)
    dest=out/('formatting-'+uuid.uuid4().hex);dest.mkdir(parents=True)
    trace=[];started=time.monotonic();paths={};checks={};plan={};repaired=[];actions=0;figures=[];vision_reviews=[]
    def event(stage,status,**detail):
        record={'step':len(trace)+1,'stage':stage,'status':status,'elapsed_seconds':round(time.monotonic()-started,3),**detail}
        trace.append(record);save(dest/'formatting-trace.json',trace)
        if progress:progress(record)
    def tool(name,**detail):
        nonlocal actions
        allowed=plan.get('skill_snapshot',skill)['manifest']['tools']
        if name not in TOOLS or name not in allowed:raise ValueError('工具未在当前skill注册：'+name)
        budget=min(24,plan.get('limits',{}).get('max_actions',24))
        if actions>=budget:raise RuntimeError('本轮排版动作预算已用完。')
        actions+=1;event('choose_tool','selected',tool=name,action=actions,budget=budget,**detail)
    def finish(status,answer):
        report=dest/'formatting-report.md'
        text='# 平台自主排版记录\n\n'+answer+'\n\n'+('\n'.join('- '+k+': '+v for k,v in paths.items()))
        text+='\n\n机器检查覆盖字体、表格结构、PDF嵌入和部分几何缺陷；尚需作者审阅整体视觉效果与科研内容。\n'
        report.write_text(text,encoding='utf-8');event('report',status)
        result={'study_dir':str(dest),'status':status,'scientific_status':'author_review_required','provider':provider,
                'answer':answer,'stop_reason':answer,'report':str(report),'paths':paths,'skill':plan.get('skill_id'),
                'checks':checks,'repairs':repaired,'trace':str(dest/'formatting-trace.json'),'private_input':source['private_input'],
                'source_run':source['run_dir'],'manuscript_run':str(dest),'human_review_required':True,
                'automatic_visual_review':bool(vision_reviews and all(v.get('all_pages_reviewed') for v in vision_reviews)),
                'vision_reviews':vision_reviews,'tool_actions':actions}
        save(dest/'formatting-result.json',result);return result
    try:
        event('load_skill','running')
        skill=load_skill();save(dest/'skill-snapshot.json',skill)
        event('load_skill','completed',skill_id=skill['id'],sha256=skill['sha256'])
        event('plan_formatting','running')
        plan=plan_typography(request,provider=provider);save(dest/'formatting-plan.json',plan)
        save(dest/'skill-snapshot.json',plan.get('skill_snapshot',skill))
        event('plan_formatting',plan['status'],profile=plan.get('font_profile'))
        if plan['status']!='ready':return finish('needs_clarification',plan.get('reason','当前工具无法满足这些排版要求，请明确支持的规范。'))
        formats=plan.get('formats',['docx','latex'])
        if not formats or set(formats)-{'docx','latex'}:raise ValueError('计划包含未注册输出格式。')
        tool('load_manuscript',reason='冻结本轮选择的原稿，不重写科研内容。')
        save(dest/'source-snapshot.json',{k:v for k,v in source.items() if k!='manuscript'})
        manuscript=copy.deepcopy(source['manuscript']);save(dest/'manuscript.json',manuscript)
        save(dest/'source-validation.json',{'scientific_content_rewritten':False,'source_sha256':source['source_sha256']})
        profile=plan['font_profile'];runtime=runtime_paths();tool('font_preflight')
        preflight=font_preflight(font_profile(profile),manuscript.get('language','zh'))
        event('font_preflight',preflight['status'],missing=preflight['missing'])
        save(dest/'font-preflight.json',preflight)
        required=('docx_python','render_docx','office_python','poppler') if 'docx' in formats else ('docx_python',)
        if preflight['missing']:return finish('blocked','缺少所选字体：'+', '.join(preflight['missing'])+'。没有使用替代字体冒充完成。')
        if not all(runtime.get(k) and Path(runtime[k]).exists() for k in required):
            return finish('blocked','文档导出或Word页面渲染服务尚未配置，不能完成自动核查。')
        existing=_existing_export(Path(source['run_dir']))
        if existing:
            old_preview=_preview_for(existing)
            if old_preview is None and 'docx' in formats:
                tool('render_manuscript',reason='旧预览缺少匹配的文稿哈希，重新渲染以避免核查错版本。')
                old_preview_dir=dest/'source-check'/'word-review'
                process=_call([runtime['docx_python'],str(ROOT/'scripts/render_manuscript.py'),str(existing/'manuscript.docx'),'--out',str(old_preview_dir),
                    '--renderer',runtime['render_docx'],'--office-python',runtime['office_python'],'--poppler',runtime['poppler']],dest/'source-check','render',130)
                old_preview=old_preview_dir/'manuscript.pdf' if process.returncode==0 else None
            tool('verify_manuscript',reason='先检查当前产物，再决定是否重导出。')
            checks=_check(existing,old_preview,profile,runtime,dest/'source-check')
            save(dest/'source-validation.json',{'scientific_content_rewritten':False,'source_sha256':source['source_sha256'],'layout':checks})
            event('inspect_source',checks['status'],findings=checks.get('findings',[]))
        same=bool(existing and _same_source(manuscript,existing))
        old_formats=set()
        if existing:
            old_formats=set(json.loads((existing/'export-manifest.json').read_text(encoding='utf-8')).get('paths',{})) & {'docx','latex'}
        reuse=bool(existing and checks.get('status')=='passed' and same and not manuscript.get('figures') and old_formats==set(formats))
        if not reuse:
            reason='source_not_compliant' if checks.get('status')!='passed' else 'figures_require_refresh' if manuscript.get('figures') else 'source_or_formats_changed'
            event('repair_layout','selected',reason=reason,tool='export_manuscript')
            repaired.append({'action':'reexport','reason':reason,'source_check':checks.get('status','not_exported')})
            event('redraw_figures','running')
            tool('regenerate_figures',reason='仅从声明式图源重绘，保留原始数值。')
            figures=_figures(manuscript,dest/'figures',profile,catalog);save(dest/'figures.json',figures)
            event('redraw_figures','completed',count=len(figures))
            save(dest/'manuscript.json',manuscript)
        for attempt in range(max_repairs+1):
            run=dest/f'attempt-{attempt+1}';exports=run/'exports';run.mkdir()
            tool('export_manuscript',operation='reuse_verified_export' if reuse else 'generate',attempt=attempt+1)
            event('export_manuscript','running',attempt=attempt+1,tool='reuse_verified_export' if reuse else 'export_manuscript')
            if reuse:
                shutil.copytree(existing,exports)
                exported=json.loads((exports/'export-manifest.json').read_text(encoding='utf-8'))
                exported['paths']={k:str(exports/Path(v).name) for k,v in exported['paths'].items()}
                exported['out_dir']=str(exports);save(exports/'export-manifest.json',exported)
            else:
                command=[runtime['docx_python'],'-m','reproproof.manuscript_export','--input',str(dest/'manuscript.json'),
                    '--out',str(exports),'--formats',*formats,'--font-profile',profile]
                if 'latex' in formats:command.append('--compile-latex')
                process=_call(command,run,'export')
                if process.returncode:return finish('blocked','文稿导出失败，原稿与日志已保留。')
                exported=json.loads(process.stdout)
            paths=exported['paths'];event('export_manuscript','completed',compile_status=exported['compile_status'])
            exported_source=json.loads((exports/'manuscript-source.json').read_text(encoding='utf-8'))
            preserved=_content(source['manuscript'])==_content(exported_source)
            save(dest/'source-validation.json',{'scientific_content_rewritten':not preserved,'content_preserved':preserved,'source_sha256':source['source_sha256']})
            if not preserved:return finish('blocked','导出内容与冻结原稿不一致，停止交付并保留诊断。')
            if 'latex' in formats and exported['compile_status']!='compiled':return finish('blocked','LaTeX源码已生成，但PDF编译未完成：'+exported['compile_status'])
            preview=None
            if 'docx' in formats:
                tool('render_manuscript');event('render_manuscript','running',attempt=attempt+1)
                preview=run/'word-review'
                process=_call([runtime['docx_python'],str(ROOT/'scripts/render_manuscript.py'),paths['docx'],'--out',str(preview),
                    '--renderer',runtime['render_docx'],'--office-python',runtime['office_python'],'--poppler',runtime['poppler']],run,'render',130)
                if process.returncode:return finish('blocked','Word页面预览生成失败，不能把未检查的版式标记为完成。')
                event('render_manuscript','completed')
            tool('verify_manuscript');checks=_check(exports,preview/'manuscript.pdf' if preview else None,profile,runtime,run)
            # Optional local multimodal review is a verification subtool. A
            # missing service is never relabelled as a successful vision pass.
            from .vision_review import vision_configuration,review_pages
            vision_config=vision_configuration();save(run/'vision-configuration.json',vision_config)
            vision_reviews=[]
            if checks['status']=='passed' and vision_config['available']:
                page_groups=[]
                if preview:page_groups.append(('word',sorted(preview.glob('page-*.png'),key=lambda p:int(p.stem.split('-')[-1]))))
                if 'latex' in formats:
                    pdf_pages=run/'latex-review';pdf_pages.mkdir()
                    poppler=Path(runtime.get('poppler',''))/'pdftoppm.exe'
                    if not poppler.is_file():return finish('needs_review','已配置视觉模型，但缺少PDF页面渲染器，无法完成视觉审查。')
                    rendered=_call([str(poppler),'-r','100','-png',paths['pdf'],str(pdf_pages/'page')],run,'pdf-pages',60)
                    if rendered.returncode:return finish('needs_review','PDF页面渲染失败，无法完成已配置的视觉审查。')
                    page_groups.append(('latex',sorted(pdf_pages.glob('page-*.png'),key=lambda p:int(p.stem.split('-')[-1]))))
                for kind,pages in page_groups:
                    tool('verify_manuscript',verification='local_vision_model',format=kind)
                    event('vision_review','running',format=kind)
                    reviewed=review_pages(pages,plan['requirements'],run/('vision-'+kind));vision_reviews.append(reviewed)
                    event('vision_review',reviewed['status'],format=kind)
                    if reviewed['status'] in {'unavailable','blocked'}:
                        save(dest/'vision-review.json',{'results':vision_reviews})
                        return finish('needs_review','确定性检查通过，但配置的视觉服务未完成全页审查；请检查服务或人工复核。')
                    if reviewed['status']=='failed':
                        checks['status']='failed';checks.setdefault('repair_actions',[]).extend(reviewed.get('repair_actions',[]))
                        checks.setdefault('findings',[]).extend({'code':'vision_'+str(f.get('code','layout')),'severity':'error','message':str(f.get('message',f)),'repairable':bool(reviewed.get('repair_actions'))} for f in reviewed.get('findings',[]))
                save(dest/'vision-review.json',{'results':vision_reviews})
            elif not vision_config['available']:
                save(dest/'vision-review.json',{'status':'not_configured','automatic_visual_review':False,'reason':vision_config.get('reason')})
            save(dest/'layout-checks.json',checks);event('verify_manuscript',checks['status'],findings=checks.get('findings',[]))
            if checks['status']=='passed':
                save(dest/'repair-record.json',repaired)
                if any(f.get('status')=='retained' for f in figures):
                    return finish('needs_review','文稿机器检查通过，但部分图件没有可重绘的声明式源文件；图中文字仍需作者确认。')
                return finish('completed','平台已读取排版skill并完成文稿处理，字体、表格与PDF等机器检查通过。'+('已依据检查结果修复原稿排版。' if repaired else '已有文稿符合要求，复用后重新渲染并核查。')+'整体视觉与科研内容仍需作者审阅。')
            if checks['status']=='blocked':return finish('blocked','机器核查缺少必要条件，请查看检查记录。')
            repair_options=checks.get('repair_actions',[])
            if attempt>=max_repairs or not repair_options:return finish('needs_review','已达到自动修复边界，仍有版式问题需作者处理；未标记为通过。')
            allowed={a.get('tool') for a in repair_options} & {'reexport','fit_figures'}
            if not allowed:return finish('needs_review','检查器发现当前注册修复工具无法处理的问题。')
            if 'fit_figures' in allowed:
                for fig in manuscript.get('figures',[]):fig['max_height_inches']=max(1.8,min(fig.get('max_height_inches',3.15)*.8,2.6))
            reuse=False
            tool('repair_layout',reason_codes=[f.get('code') for f in checks.get('findings',[])])
            save(dest/'manuscript.json',manuscript)
            repair={'attempt':attempt+1,'tools':sorted(allowed),'finding_codes':[f.get('code') for f in checks.get('findings',[])]}
            repaired.append(repair);save(dest/'repair-record.json',repaired);event('repair_layout','selected',**repair)
    except Exception as exc:
        event('failure','failed',error_type=type(exc).__name__,message=str(exc))
        return finish('blocked','排版流程未完成：'+type(exc).__name__+'：'+str(exc))
