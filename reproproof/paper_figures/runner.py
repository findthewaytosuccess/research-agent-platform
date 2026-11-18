"""Versioned task lifecycle with bounded owned workers and publication gates."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
from .contracts import VERSION,POLICY,FigureFailure,digest,fingerprint,enforce_policy,save,checked_artifacts
from .data import load_data,prepare_panels,df_former,write_rows

ROOT=Path(__file__).resolve().parents[2]

def load_request(path):
    path=Path(path).resolve();request=json.loads(path.read_text(encoding='utf-8'))
    for key in ('data_path','method_path','reference_image','experiment_bundle'):
        if request.get(key) and not Path(request[key]).is_absolute():request[key]=str((path.parent/request[key]).resolve())
    return request

def _owner_alive(pid):
    """Do not use os.kill(pid, 0) on Windows: it is not a safe liveness probe."""
    if os.name=='nt':
        import ctypes
        api=ctypes.WinDLL('kernel32',use_last_error=True)
        api.OpenProcess.restype=ctypes.c_void_p
        handle=api.OpenProcess(0x1000,False,pid)
        if not handle:return ctypes.get_last_error()!=87
        code=ctypes.c_ulong();api.GetExitCodeProcess(ctypes.c_void_p(handle),ctypes.byref(code));api.CloseHandle(ctypes.c_void_p(handle))
        return code.value==259
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True

def cancelled(task,event):return (event is not None and event.is_set()) or (Path(task)/'cancel.request').exists()

def execute(command,cwd,task,label,timeout=120,cancel_event=None,log_dir=None):
    from ..formatting_agent import _environment
    cwd=Path(cwd);logs=Path(log_dir or cwd);logs.mkdir(parents=True,exist_ok=True);started=time.monotonic()
    if type(timeout) not in (int,float) or not 1<=timeout<=450:raise FigureFailure('invalid_spec','Execution timeout must be within 1-450 seconds.')
    with (logs/(label+'.stdout.log')).open('wb') as stdout,(logs/(label+'.stderr.log')).open('wb') as stderr:
        environment=_environment();environment.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
        save(logs/(label+'-environment.json'),{'inherited_names':sorted(environment),'credentials_inherited':False,'thread_limit':1})
        process=subprocess.Popen(command,cwd=cwd,env=environment,stdin=subprocess.DEVNULL,stdout=stdout,stderr=stderr,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        save(logs/(label+'-process.json'),{'pid':process.pid,'command':command,'owned_by':str(task),'timeout_seconds':timeout})
        try:
            while process.poll() is None:
                if cancelled(task,cancel_event):raise FigureFailure('cancelled','Cancelled this task; prior published versions are preserved.')
                if time.monotonic()-started>timeout:raise FigureFailure('timeout','Owned worker exceeded execution budget.',stage=label)
                time.sleep(.08)
        finally:
            if process.poll() is None:process.kill();process.wait(timeout=5)
    if process.returncode:raise FigureFailure('execution_failed','Worker exited unsuccessfully; see '+label+'.stderr.log',exit_code=process.returncode)
    return process.returncode

def _prepare(request,candidate):
    original=Path(request.get('data_path',''))
    rows,overview=load_data(original,request.get('units'))
    copied=candidate/('input'+original.suffix.lower());shutil.copyfile(original,copied)
    if digest(copied)!=overview['sha256']:raise FigureFailure('input_changed','Input changed while freezing it.')
    save(candidate/'data-overview.json',overview)
    if request.get('experiment_bundle'):
        from ..manuscript import verified_evidence
        bundle=Path(request['experiment_bundle']).resolve()
        evidence=verified_evidence(bundle)
        # A replay script reads its immutable snapshot; require byte identity with an
        # independently verified bundle member, not a mutable external pathname.
        if not original.resolve().is_relative_to(bundle) and not any(
            p.is_file() and p.suffix==original.suffix and digest(p)==overview['sha256'] for p in (bundle/'raw').rglob('*')):
            raise FigureFailure('input_mismatch','Input does not match a verified experiment artifact.')
        save(candidate/'experiment-verification.json',evidence)
    statistics=None;working=copy.deepcopy(request)
    if request.get('statistics',{}).get('mode')=='df_former':
        statistics=df_former(rows,overview,request['statistics'],candidate)
        rule=request.get('df_rule','mean')
        if rule not in {'mean','best'}:raise FigureFailure('invalid_spec','DF rule must be mean or best.')
        summary=statistics[rule];long=[]
        for r in summary:
            for result in ('win','tie','loss'):long.append({'assembly':r['assembly_regime'],'size':r['size_group'],'outcome':result,'count':r[result]})
        if not any(r['denominator'] for r in summary):raise FigureFailure('needs_data','No complete DF-Former comparison instances.',missing_repeats=statistics['missing_repeats'])
        datafile=candidate/'df-plot-input.json';save(datafile,long);plot_rows,plot_overview=load_data(datafile,{'count':'instances'})
        working['panels']=[{'id':'df_'+group,'kind':'grouped_bar','title':group+' assembly — '+rule,'x':'size','y':'count','series':'outcome',
            'filter':{'assembly':group},'unit':'instances','number_type':'integer','aggregate':'none'} for group in sorted({r['assembly'] for r in long})]
        if {r['size'] for r in long}<={'Small','Medium','Large'}:
            for p in working['panels']:p['x_order']=['Small','Medium','Large']
        panels,table,pending=prepare_panels(plot_rows,plot_overview,working)
        for row in table:
            summary_row=next(s for s in summary if 'df_'+s['assembly_regime']==row['panel_id'] and str(s['size_group'])==row['x_key'])
            row.update(df_rule=rule,complete_instances=summary_row['denominator'],planned_instances=summary_row['planned_total'],candidate_repeats=1,baseline_repeats=10)
        if statistics['missing_definitions']:pending.append({'status':'needs_definition','reason':'Missing planned instance registry; observed complete comparisons were still computed.'})
    else:panels,table,pending=prepare_panels(rows,overview,working)
    write_rows(candidate/'plot_data.csv',table)
    save(candidate/'plot_data.json',table)
    return {'panels':panels,'pending':pending,'overview':overview,'statistics':statistics,'style':request.get('style',{}),
        'data_kind':request.get('data_kind','user_supplied'),'formula_version':'explicit-group-reduce-v1',
        'operation_order':['filter','group_by_series_and_x_key','aggregate_repeats','error_bounds','sort_x_keys'],
        'snapshot':copied.name},working

def run_figure(request,out,*,resume=None,patch=None,cancel_event=None,progress=None):
    root=Path(out).resolve();root.mkdir(parents=True,exist_ok=True)
    if resume:
        task=Path(resume).resolve()
        if not task.is_relative_to(root) or not task.name.startswith('paper-figure-') or not (task/'request.json').is_file():raise ValueError('Resume must identify a figure task inside the output root.')
        saved=json.loads((task/'request.json').read_text(encoding='utf-8'));request=copy.deepcopy(request or saved)
    else:
        task=root/('paper-figure-'+uuid.uuid4().hex);task.mkdir();request=copy.deepcopy(request)
    lock=task/'task.lock'
    if resume and lock.exists():
        try:
            if not _owner_alive(int(lock.read_text(encoding='utf-8'))):lock.unlink()
        except (ValueError,OSError):pass
    try:
        fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.write(fd,str(os.getpid()).encode());os.close(fd)
    except FileExistsError:
        return {'status':'busy','study_dir':str(task),'artifacts':{},'paths':{},'reason':'This task already has an active owner; no artifacts were changed.'}
    if resume:(task/'cancel.request').unlink(missing_ok=True)
    invocation=uuid.uuid4().hex[:12]
    started=time.monotonic();trace=[];candidate=None;paths={}
    def event(stage,status,**details):
        trace.append({'stage':stage,'status':status,'elapsed_seconds':round(time.monotonic()-started,3),**details})
        save(task/'trace.json',trace)
        save(task/('trace-'+invocation+'.json'),trace)
        if progress:progress({'stage':stage,'status':status,'study_dir':str(task),**details})
    def finish(status,reason,**extras):
        diagnostics=dict(paths)
        if candidate is not None:
            for name in ('request.json','data-overview.json','input-identity.json','prepared.json','numeric-checks.json','caption-checks.json','paper-checks.json','method-sources.json','method-graph.json','df-statistics.json','render.stderr.log'):
                if (candidate/name).is_file():diagnostics.setdefault(name,str(candidate/name))
        public=paths if status=='completed' else {k:v for k,v in diagnostics.items() if k not in {'png','pdf','svg','drawio','paper_pdf','bundle'}}
        result={'status':status,'study_dir':str(task),'run_dir':str(candidate or task),'engine':'matplotlib','report':str(task/'report.md'),'artifacts':public,'paths':public,
            'candidate_artifacts':diagnostics,'image_path':public.get('png'),'scientific_status':'technical_checks_only','policy':POLICY,'reason':reason,'stop_reason':reason,
            'elapsed_seconds':round(time.monotonic()-started,3),**extras}
        event('report',status);save(task/'result.json',result)
        (task/'report.md').write_text('# Paper figure task\n\n'+reason+'\n\nStatus: '+status+'\n\nTask: `'+str(task)+'`\n\n'+
            'Image generation and enhancement: disabled. Raw arrays are checked without normalization, interpolation or optimal matching. Technical validation does not establish scientific truth.\n\n'+
            ('Published downloads:' if status=='completed' else 'Unpublished candidate / diagnostic files (not accepted paper figures):')+'\n\n'+
            '\n'.join('- ['+k+']('+Path(v).relative_to(task).as_posix()+')' for k,v in diagnostics.items())+
            '\n\n[Full result and missing items](result.json) · [Execution trace](trace.json) · [Frozen request](request.json)\n',encoding='utf-8')
        return result
    try:
        if not isinstance(request,dict):raise FigureFailure('invalid_spec','Figure request must be an object.')
        enforce_policy(request)
        if patch:
            allowed={'panel_id','legend','font_size','line_width','palette','height_inches','columns'}
            if not isinstance(patch,dict) or set(patch)-allowed:raise FigureFailure('patch_rejected','Local edits may only change declared style fields; data/statistics changes require a new request.')
            if patch.get('panel_id'):
                if set(patch)-{'panel_id','legend'}:raise FigureFailure('patch_rejected','Panel-local edits currently support legend placement only.')
                target=next((p for p in request.get('panels',[]) if p['id']==patch['panel_id']),None)
                if target is None:raise FigureFailure('patch_rejected','Unknown panel ID.')
                target['legend']=patch['legend']
            else:request.setdefault('style',{}).update(patch)
        save(task/'request.json',request);event('preflight','running')
        if cancelled(task,cancel_event):raise FigureFailure('cancelled','Task cancelled before reading data.')
        source=Path(request.get('data_path') or request.get('method_path') or '')
        if not source.is_file():raise FigureFailure('needs_data','Required measurement or method file is absent.',path=str(source))
        if patch and (task/'published.json').is_file():
            published=json.loads((task/'published.json').read_text(encoding='utf-8'))
            prior_folder=Path(published['candidate']).resolve()
            if not prior_folder.is_relative_to(task):raise FigureFailure('stale_artifact','Published candidate is outside its task.')
            prior_identity=json.loads((prior_folder/'input-identity.json').read_text(encoding='utf-8'))
            if digest(source)!=prior_identity['input_sha256']:raise FigureFailure('input_changed','A style-only edit cannot silently replace the frozen input. Submit changed data as a new task.')
        dependencies=[*Path(__file__).parent.glob('*.py'),ROOT/'reproproof/adapters/paired_comparison.py',ROOT/'reproproof/template_export.py']
        code_hash=fingerprint({str(p.relative_to(ROOT)):digest(p) for p in dependencies})
        identity={'request':request,'input_sha256':digest(source),'code_sha256':code_hash,'version':VERSION,'policy':POLICY}
        from .render import style_config
        fonts=style_config(request.get('style'));identity['font_sha256']=fonts['font_sha256'];identity['cjk_font_sha256']=fonts.get('cjk_font_sha256')
        if request.get('review',{}).get('mode')=='vision':
            from ..vision_review import vision_configuration
            cfg=vision_configuration();identity['vision_model']=cfg.get('model');identity['vision_available']=cfg.get('available')
        template=request.get('template')
        if template:
            from ..template_registry import get_template
            try:identity['template_sha256']=get_template(template['id'])['asset_sha256']
            except (OSError,ValueError,KeyError):identity['template_sha256']='unavailable'
        if request.get('reference_image'):
            ref=Path(request['reference_image'])
            if not ref.is_file():raise FigureFailure('needs_reference','Reference image is missing.')
            identity['reference_sha256']=digest(ref)
        key=fingerprint(identity)
        current=task/'published.json'
        if current.is_file() and not patch:
            old=json.loads(current.read_text(encoding='utf-8'))
            folder=Path(old['candidate'])
            if old.get('cache_key')==key and folder.is_relative_to(task) and old.get('policy')==POLICY:
                if all((folder/n).is_file() and digest(folder/n)==h for n,h in old['files'].items()):
                    paths=old['artifacts'];return finish('completed','Reused a hash-verified deterministic version.',cache_hit=True,published_version=folder.name)
        candidate=task/('candidate-'+uuid.uuid4().hex[:12]);candidate.mkdir();run_id=candidate.name
        save(candidate/'request.json',request);save(candidate/'input-identity.json',identity);event('prepare','running',candidate=run_id)
        if request.get('kind','statistical')=='method':
            from .methods import prepare_method
            prepared=prepare_method(request,candidate);working=request
        else:prepared,working=_prepare(request,candidate)
        snapshot=next(candidate.glob('input.*'))
        if digest(snapshot)!=identity['input_sha256']:raise FigureFailure('input_changed','Source changed between fingerprinting and freezing.')
        if request.get('reference_image'):
            from .review import reference_style
            reference=Path(request['reference_image']);frozen_reference=candidate/('reference'+reference.suffix.lower());shutil.copyfile(reference,frozen_reference)
            if digest(frozen_reference)!=identity['reference_sha256']:raise FigureFailure('input_changed','Reference changed while freezing it.')
            ids=[s['id'] for p in prepared.get('panels',[]) for s in p['series']] or [n['id'] for n in prepared['graph']['nodes']]
            measured=reference_style(frozen_reference,ids)
            measured['applied']=[k for k in ('palette','columns','height_inches') if k not in prepared.get('style',{})]
            prepared.setdefault('style',{}).setdefault('palette',measured['palette'])
            prepared['style'].setdefault('columns',min(measured['estimated_columns'],len(prepared.get('panels',[])) or 2))
            import math
            target_columns=prepared['style']['columns'];target_rows=math.ceil(max(1,len(prepared.get('panels',[])))/target_columns)
            proposed_height=prepared['style'].get('width_inches',6.8)/measured['aspect_ratio']*target_rows*measured['estimated_columns']/target_columns
            prepared['style'].setdefault('height_inches',max(2,min(18,proposed_height)))
            save(candidate/'reference-style.json',measured)
        if patch:save(candidate/'local-edit.json',{'patch':patch,'input_sha256':identity['input_sha256'],'plot_data_sha256':digest(candidate/'plot_data.csv') if (candidate/'plot_data.csv').exists() else None,'statistics_redefined':False})
        paper_status={'status':'not_requested'}
        if template:
            from .paper import measure_template
            try:
                dimensions=measure_template(template,candidate,task,cancel_event)
                prepared.setdefault('style',{})['width_inches']=dimensions['width_inches']
                if dimensions['width_inches']<4:prepared['style'].setdefault('columns',1)
                paper_status={'status':'dimensions_measured','dimensions':dimensions}
            except (FigureFailure,OSError,ValueError) as exc:paper_status={'status':'unavailable','reason':str(exc)}
        prepared['run_id']=run_id;save(candidate/'prepared.json',prepared)
        if not prepared.get('panels') and prepared.get('kind')!='method':return finish('needs_definition','No renderable panels; missing definitions/data are recorded.',pending=prepared['pending'])
        event('render','running')
        execute([sys.executable,'-m','reproproof.paper_figures.worker','--candidate',str(candidate)],ROOT,task,'render',request.get('timeout_seconds',120),cancel_event,log_dir=candidate)
        from .render import verify
        if prepared.get('kind')=='method':
            from .methods import verify_method
            numeric=verify_method(prepared,json.loads((candidate/'method-artists.json').read_text(encoding='utf-8')),candidate/'figure.svg')
        else:numeric=verify(prepared,json.loads((candidate/'render-calls.json').read_text(encoding='utf-8')),json.loads((candidate/'artist-data.json').read_text(encoding='utf-8')))
        save(candidate/'numeric-checks.json',numeric);event('verify',numeric['status'])
        from .review import caption_check,visual_review,review_outcome
        method_caption=request.get('caption') or {}
        if isinstance(method_caption,str):method_caption={'text':method_caption}
        caption=caption_check(working,prepared.get('panels',[]),prepared.get('statistics')) if prepared.get('kind')!='method' else {'status':'passed','issues':[],'text':method_caption.get('text','Method structure reconstructed from cited source passages; no image generation.'),'aggregation':'structure','body_reference':request.get('body_reference','')}
        save(candidate/'caption-checks.json',caption);(candidate/'caption.txt').write_text(caption['text'],encoding='utf-8')
        if prepared.get('data_kind')=='test_fixture':
            caption['text']='TEST FIXTURE, NOT EXPERIMENTAL FINDINGS. '+caption['text'];save(candidate/'caption-checks.json',caption);(candidate/'caption.txt').write_text(caption['text'],encoding='utf-8')
        reviews=[];review_mode=request.get('review',{}).get('mode','geometry');layout=json.loads((candidate/'layout-review.json').read_text(encoding='utf-8'))
        review=layout
        if review_mode=='vision':
            elements=[p['id']+'.legend' for p in prepared.get('panels',[])]+[p['id']+'.axes' for p in prepared.get('panels',[])] or [n['id'] for n in prepared['graph']['nodes']]
            review=visual_review(candidate/'figure.png',prepared,elements,numeric);reviews.append(review);save(candidate/'visual-review.json',review)
        repairs=[];budget=request.get('review',{}).get('max_repairs',1)
        if type(budget) is not int or not 0<=budget<=2:raise FigureFailure('invalid_spec','Review repair budget must be 0-2.')
        for attempt in range(budget):
            if review['status'] in {'review_error','not_configured'} or numeric['status']!='passed':break
            fixes={};panel_fixes={}
            for issue in review.get('issues',[]) or []:
                action=dict(issue.get('patch') or issue.get('repair') or {})
                pid=issue.get('element_id','').removesuffix('.legend')
                if 'legend' in action and any(p['id']==pid for p in prepared.get('panels',[])):panel_fixes[pid]=action.pop('legend')
                fixes.update(action)
            if not fixes and not panel_fixes:break
            old=candidate;candidate=task/('candidate-'+uuid.uuid4().hex[:12]);candidate.mkdir();run_id=candidate.name
            inputs={'request.json','input-identity.json','data-overview.json','experiment-verification.json','df-input.csv','df-statistics.json','df-mean.csv','df-best.csv','df-plot-input.json','plot_data.csv','plot_data.json','method-sources.json','method-graph.json','template-dimensions.json','reference-style.json','caption.txt','caption-checks.json'}
            for p in old.iterdir():
                if p.is_file() and (p.name in inputs or p.name.startswith(('input.','reference.'))):shutil.copyfile(p,candidate/p.name)
            if (old/'template-probe').is_dir():shutil.copytree(old/'template-probe',candidate/'template-probe',ignore=shutil.ignore_patterns('*.pdf','*.png','*.log','*.xdv','*.aux'))
            before=digest(old/'plot_data.csv') if (old/'plot_data.csv').exists() else digest(old/'method-graph.json')
            prepared.setdefault('style',{}).update(fixes);prepared['run_id']=run_id;save(candidate/'prepared.json',prepared)
            for p in prepared.get('panels',[]):
                if p['id'] in panel_fixes:p['legend']=panel_fixes[p['id']]
            save(candidate/'prepared.json',prepared)
            event('repair_layout','running',candidate=run_id,patch=fixes,panel_patches=panel_fixes)
            execute([sys.executable,'-m','reproproof.paper_figures.worker','--candidate',str(candidate)],ROOT,task,'render',request.get('timeout_seconds',120),cancel_event,log_dir=candidate)
            if prepared.get('kind')=='method':numeric=verify_method(prepared,json.loads((candidate/'method-artists.json').read_text(encoding='utf-8')),candidate/'figure.svg')
            else:numeric=verify(prepared,json.loads((candidate/'render-calls.json').read_text(encoding='utf-8')),json.loads((candidate/'artist-data.json').read_text(encoding='utf-8')))
            save(candidate/'numeric-checks.json',numeric)
            after=digest(candidate/'plot_data.csv') if (candidate/'plot_data.csv').exists() else digest(candidate/'method-graph.json')
            repairs.append({'from_candidate':old.name,'to_candidate':candidate.name,'patch':fixes,'panel_patches':panel_fixes,'data_unchanged':before==after,'numeric_status':numeric['status']})
            if before!=after:raise FigureFailure('validation_failed','A layout repair changed the plotting data.')
            review=json.loads((candidate/'layout-review.json').read_text(encoding='utf-8'))
            if review_mode=='vision':review=visual_review(candidate/'figure.png',prepared,elements,numeric);reviews.append(review);save(candidate/'visual-review.json',review)
        if reviews:review=review_outcome(reviews,budget)
        if len(repairs)>=budget and any(i['severity']=='critical' for i in review.get('issues',[]) or []):review['status']='repair_exhausted'
        save(candidate/'repair-record.json',{'repairs':repairs,'final_review':review,'max_repairs':budget})
        if paper_status['status']=='dimensions_measured':
            from .paper import compile_page
            try:paper_status=compile_page(template,candidate,task,caption,cancel_event)
            except (FigureFailure,OSError,ValueError) as exc:paper_status={'status':'failed','reason':str(exc)}
        save(candidate/'paper-checks.json',paper_status)
        render_manifest=json.loads((candidate/'render-manifest.json').read_text(encoding='utf-8'))
        checked_artifacts(candidate,['figure.pdf','figure.png','figure.svg'],run_id)
        from .contracts import inspect_exports
        save(candidate/'export-checks.json',inspect_exports(candidate))
        paths={k:str(candidate/n) for k,n in [('png','figure.png'),('pdf','figure.pdf'),('svg','figure.svg'),('data','plot_data.csv'),('checks','numeric-checks.json'),('spec','prepared.json'),('caption','caption.txt')] if (candidate/n).is_file()}
        if (candidate/'figure.drawio').exists():paths['drawio']=str(candidate/'figure.drawio')
        if (candidate/'paper.pdf').exists():paths['paper_pdf']=str(candidate/'paper.pdf')
        script='''import json,sys\nfrom pathlib import Path\nhere=Path(__file__).resolve().parent\nfor root in [Path.cwd(),*here.parents]:\n    if (root/'reproproof').is_dir():sys.path.insert(0,str(root));break\nfrom reproproof.paper_figures.runner import run_figure\nfrom reproproof.paper_figures.contracts import digest\nreq=json.loads((here/'request.json').read_text(encoding='utf-8'))\nidentity=json.loads((here/'input-identity.json').read_text(encoding='utf-8'))\nsource=next(here.glob('input.*'))\nassert digest(source)==identity['input_sha256'], 'Frozen input changed'\nreq['method_path' if req.get('kind')=='method' else 'data_path']=str(source)\nprint(run_figure(req,here/'replayed'))\n'''
        script=script.replace("print(run_figure(req,here/'replayed'))", "reference=next(here.glob('reference.*'),None)\nif reference:\n    assert digest(reference)==identity['reference_sha256'], 'Frozen reference changed'\n    req['reference_image']=str(reference)\nprint(run_figure(req,here/'replayed'))")
        (candidate/'render.py').write_text(script,encoding='utf-8');paths['script']=str(candidate/'render.py')
        if cancelled(task,cancel_event):raise FigureFailure('cancelled','Task cancelled before publication.')
        if numeric['status']!='passed' or caption['status']!='passed':return finish('validation_failed','Numerical/structural or caption check failed; no version published.',checks=numeric,caption=caption)
        if prepared.get('pending'):return finish('partial','Valid panels exported; unresolved panels/definitions remain.',pending=prepared['pending'])
        if review['status'] in {'review_error','not_configured','needs_revision','repair_exhausted'} or any(i['severity']=='critical' for i in review.get('issues',[]) or []):return finish('review_pending','Review failed or contains unresolved issues; it was not converted into an empty passing result.',review=review)
        if template and paper_status['status']!='passed' and template.get('required',False):return finish('layout_pending','Standalone figure is valid; mandatory paper-layout check is incomplete.',paper_check=paper_status)
        import zipfile
        with zipfile.ZipFile(candidate/'figure-source.zip','w',zipfile.ZIP_DEFLATED) as archive:
            for p in candidate.rglob('*'):
                if p.is_file() and p.name!='figure-source.zip' and '__pycache__' not in p.parts:archive.write(p,p.relative_to(candidate).as_posix())
        paths['bundle']=str(candidate/'figure-source.zip')
        files={p.name:digest(p) for p in candidate.iterdir() if p.is_file()};save(candidate/'candidate-manifest.json',{'run_id':run_id,'cache_key':key,'policy':POLICY,'files':files})
        save(task/'published.json',{'candidate':str(candidate),'cache_key':key,'policy':POLICY,'files':files,'artifacts':paths})
        return finish('completed','Deterministic figure exported and independently checked. Scientific interpretation and aesthetic review remain scoped.',
            checks=numeric,review=review,paper_check=paper_status,cache_hit=False,published_version=run_id,data_kind=prepared.get('data_kind'))
    except FigureFailure as exc:return finish(exc.status,str(exc),details=exc.details)
    except Exception as exc:return finish('failed',type(exc).__name__+': '+str(exc))
    finally:lock.unlink(missing_ok=True)
