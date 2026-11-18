"""Style transfer and strict review states. Vision reads images; it never generates them."""
import base64
import hashlib
import json
import os
from pathlib import Path
import time
from urllib import request,error
from .contracts import FigureFailure,digest,save

def reference_style(path,series_ids):
    from PIL import Image
    import numpy as np
    path=Path(path).resolve()
    if not path.is_file():raise FigureFailure('needs_reference','Reference image is absent.')
    try:
        with Image.open(path) as source:
            im=source.convert('RGB');width,height=im.size;im.thumbnail((600,600));a=np.asarray(im)
            pixels=a.reshape(-1,3);colored=pixels[(pixels.max(axis=1)-pixels.min(axis=1)>45)&(pixels.min(axis=1)<210)]
            colors=[]
            if len(colored):
                q=(colored//24)*24;unique,counts=np.unique(q,axis=0,return_counts=True)
                for index in np.argsort(counts)[::-1]:
                    c=unique[index]
                    if all(np.linalg.norm(c.astype(float)-v)>70 for v in colors):colors.append(c)
                    if len(colors)>=8:break
            density=(a.min(axis=2)<210).mean(axis=0);active=density>.04;segments=[];start=None
            for i,v in enumerate([*active,False]):
                if v and start is None:start=i
                elif not v and start is not None:
                    if i-start>len(active)*.10:segments.append([start,i])
                    start=None
            columns=max(1,min(4,len(segments)))
    except (OSError,ValueError):raise FigureFailure('reference_error','Reference must be a readable PNG/JPEG image; no numeric data are inferred from pixels.')
    palette=['#'+''.join(f'{int(v):02X}' for v in c) for c in colors]
    return {'path':str(path),'sha256':digest(path),'aspect_ratio':width/height,'estimated_columns':columns,
        'palette':{name:palette[int(hashlib.sha256(name.encode()).hexdigest()[:8],16)%len(palette)] for name in sorted(set(series_ids))} if palette else {},
        'adopted':['palette','aspect_ratio','estimated_columns'],'font_from_pixels':'not_identified_use_explicit_font_config',
        'numerical_values_extracted':False,'layout_estimate_requires_review':True}

def validate_review(value,element_ids):
    if not isinstance(value,dict) or set(value)!={'status','issues'} or value['status'] not in {'passed','needs_revision'} or not isinstance(value['issues'],list):raise FigureFailure('review_error','Critic JSON missing required fields or invalid status.')
    for issue in value['issues']:
        if not isinstance(issue,dict) or not {'element_id','severity','message','rule','patch'}<=set(issue):raise FigureFailure('review_error','Critic issue is incomplete.')
        if issue['element_id'] not in element_ids or issue['severity'] not in {'critical','warning'}:raise FigureFailure('review_error','Critic issue has unknown element/severity.')
        if not isinstance(issue['patch'],dict) or set(issue['patch'])-{'legend','font_size','line_width'}:raise FigureFailure('review_error','Critic may only propose bounded style repairs.')
    if value['status']=='passed' and value['issues']:raise FigureFailure('review_error','Critic claimed passed with unresolved issues.')
    return value

def visual_review(png,spec,elements,numeric_report,respond=None):
    from ..vision_review import vision_configuration
    from ..planner import local_chat_url,NoRedirect
    ids=set(elements);started=time.monotonic()
    result={'status':'not_configured','issues':None,'calls':[],'image_sha256':digest(png),'numerical_check':numeric_report['status']}
    try:
        if respond is None:
            config=vision_configuration()
            if not config.get('available'):result['reason']=config.get('reason');return result
            overview={'style':spec.get('style'),'source_overview':spec.get('overview'),'data_kind':spec.get('data_kind'),'panels':[],'graph':spec.get('graph'),'raw_arrays_checked_separately':True}
            for panel in spec.get('panels',[]):
                view={k:v for k,v in panel.items() if k!='series'}
                view['series']=[{'id':s['id'],'label':s['label'],'points':len(s['y']),'y_min':min(s['y']),'y_max':max(s['y']),'repeat_counts':sorted(set(s['n']))} for s in panel['series']]
                overview['panels'].append(view)
            location=Path(png).with_name('element-map.json')
            overview['element_locations']=json.loads(location.read_text(encoding='utf-8')) if location.is_file() else {'location':'method-artists.json'}
            payload={'model':config['model'],'response_format':{'type':'json_object'},'max_tokens':2000,'messages':[
                {'role':'system','content':'Review the rendered scientific plot. Return JSON with exactly status (passed/needs_revision) and issues. Each issue: element_id from supplied IDs, severity critical/warning, rule, message, patch (only legend/font_size/line_width suggestions). Invalid or unseen content must not be passed. Judge actual layout at target size, not scientific truth from pixels. No image generation or code execution.'},
                {'role':'user','content':[{'type':'text','text':json.dumps({'spec':overview,'element_ids':list(ids),'independent_numeric_check':numeric_report},ensure_ascii=False)},
                {'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode(Path(png).read_bytes()).decode()}}]}]}
            headers={'Content-Type':'application/json'}
            if os.getenv('LOCAL_VISION_API_KEY'):headers['Authorization']='Bearer '+os.environ['LOCAL_VISION_API_KEY']
            opener=request.build_opener(request.ProxyHandler({}),NoRedirect)
            url=local_chat_url(os.environ.get('LOCAL_VISION_BASE_URL',''))
            result['calls'].append({'model':config['model'],'status':'calling','attempted':True})
            with opener.open(request.Request(url,data=json.dumps(payload).encode(),headers=headers),timeout=45) as response:raw=response.read(128*1024+1)
            if len(raw)>128*1024:raise ValueError('Vision response too large')
            body=json.loads(raw);choice=body['choices'][0]
            result['calls'][-1].update(status='received',elapsed_seconds=time.monotonic()-started,usage=body.get('usage'))
            if choice.get('finish_reason')!='stop':raise ValueError('Incomplete critic response')
            value=json.loads(choice['message']['content'])
        else:value=respond({'image':str(png),'spec':spec,'elements':elements,'numeric_report':numeric_report})
        validated=validate_review(value,ids);result.update(validated)
    except Exception as exc:
        result.update(status='review_error',issues=None,error=type(exc).__name__+': '+str(exc),elapsed_seconds=time.monotonic()-started)
        if result['calls']:result['calls'][-1].update(status='failed',elapsed_seconds=time.monotonic()-started)
    return result

def review_outcome(reviews,budget):
    if not reviews:return {'status':'not_reviewed','issues':None}
    last=reviews[-1]
    if last['status'] in {'review_error','not_configured'}:return dict(last)
    critical=[i for i in last['issues'] if i['severity']=='critical']
    return {**last,'status':'repair_exhausted' if critical and len(reviews)>=budget+1 else last['status'],'issues':last['issues']}

def caption_check(request,panels,statistics=None):
    caption=request.get('caption',{});body=request.get('body_reference','');issues=[]
    if isinstance(caption,str):caption={'text':caption}
    rule=request.get('df_rule','mean') if statistics else None
    actual=rule or (panels[0]['aggregation'] if panels and len({p['aggregation'] for p in panels})==1 else 'mixed')
    if caption.get('aggregation') and caption['aggregation']!=actual:issues.append({'severity':'critical','rule':'caption_aggregation_mismatch','expected':actual,'actual':caption['aggregation']})
    text=caption.get('text','')+' '+body
    if statistics and rule=='mean' and any(w in text.lower() for w in ('best run','best-value','最好值','最优单次')):issues.append({'severity':'critical','rule':'text_says_best_but_plot_uses_mean'})
    if statistics and rule=='best' and any(w in text.lower() for w in ('baseline mean','基线均值')):issues.append({'severity':'critical','rule':'text_says_mean_but_plot_uses_best'})
    if statistics:
        generated=('DF-Former: one run per instance. Each of four baselines: 10 repeats. '+
            ('Compare against the minimum of the four per-algorithm means. ' if rule=='mean' else 'Independent best-value comparison: minimum of the best runs of the four algorithms. ')+
            'Win/tie/loss denominators contain only complete comparable instances; missing repeats and planned totals are reported separately. No cross-seed uncertainty is attributed to the single candidate run.')
    else:
        descriptions=[]
        for p in panels:
            counts=sorted({n for s in p['series'] for n in s['n']});err=p['error']
            descriptions.append(f"{p['id']}: {p['metric']} ({p['unit']}), aggregation={p['aggregation']}, repetitions per point={counts}. "+
                (f"Error={err['type']}, ddof=1, sampling unit={err['basis']}; {err.get('formula','')}." if err else 'No repeated-seed error estimate is shown.'))
        generated=' '.join(descriptions)
    return {'status':'failed' if issues else 'passed','issues':issues,'aggregation':actual,'text':caption.get('text') or generated,'generated_definition':generated,'body_reference':body}
