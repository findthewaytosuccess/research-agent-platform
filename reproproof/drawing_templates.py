"""Pinned PPTX drawing library; keep native editable shapes and original references."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid
from .authoring_loop import save
ROOT=Path(__file__).resolve().parents[1]
LIBRARY=ROOT/'templates/diagrams/user-deep-learning'

def catalog():
    path=LIBRARY/'catalog.json'
    if not path.is_file():return {'templates':[]}
    c=json.loads(path.read_text(encoding='utf-8'));source=LIBRARY/'original.pptx'
    if hashlib.sha256(source.read_bytes()).hexdigest()!=c['sha256']:raise ValueError('Drawing template checksum changed; re-register it before use.')
    return c

def select_slide(request):
    text=request.casefold()
    match=re.search(r'(?:第\s*|slide\s*)(\d+)\s*(?:页|张|slide)?',text)
    if match:return int(match.group(1))
    for terms,index in [(r'cbam',24),(r'swin',27),(r'vit|visual transformer',28),(r'transformer|变换器',26),
                        (r'attention.?u.?net',40),(r'u.?net\+\+',33),(r'u.?net',14),(r'残差|resnet|residual',23),
                        (r'多头注意力|multi.head attention',30),(r'lstm',41),(r'gan|生成对抗',36),
                        (r'mlp|感知器',13),(r'全连接|fully.connected',12),(r'cnn|卷积',7)]:
        if re.search(terms,text):return index
    return 1

def use_template(slide,out,replacements=None,*,inprocess_office=False):
    c=catalog();replacements=replacements or []
    if type(slide) is not int or not 1<=slide<=len(c.get('slides',[])):raise ValueError('Template slide is unavailable.')
    if not isinstance(replacements,list) or len(replacements)>30:raise ValueError('At most 30 text replacements')
    for item in replacements:
        if not isinstance(item,dict) or set(item)!={'old','new'} or any(not isinstance(item[k],str) or not 1<=len(item[k])<=160 for k in ('old','new')):raise ValueError('Replacements require bounded old/new text')
    dest=Path(out).resolve()/('illustration-'+uuid.uuid4().hex);dest.mkdir(parents=True)
    request={'slide':slide,'replacements':replacements};save(dest/'template-request.json',request)
    from .formatting_agent import _environment
    cmd=[sys.executable,'-m','reproproof.template_figure_worker','--template',str(LIBRARY/'original.pptx'),'--input',str(dest/'template-request.json'),'--out',str(dest)]
    try:
        if inprocess_office:
            from .template_figure_worker import main
            main(cmd[3:])
        else:
            p=subprocess.run(cmd,cwd=ROOT,env=_environment(),capture_output=True,timeout=80,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            (dest/'pptx.stdout.log').write_bytes(p.stdout);(dest/'pptx.stderr.log').write_bytes(p.stderr)
        result=json.loads((dest/'pptx-result.json').read_text(encoding='utf-8'))
    except (OSError,ValueError,ImportError,subprocess.TimeoutExpired) as exc:result={'status':'blocked','artifacts':{},'reason':str(exc)}
    result.update(study_dir=str(dest),scientific_status='illustration_only',template_id=c['id'],template_sha256=c['sha256'],
        template_slide=slide,template_inventory=c['slides'][slide-1],assumptions=['Native template slide copied; example parameters and cited source figures remain those of the template, not a verified user model.'])
    save(dest/'figure-result.json',result);save(dest/'template-origin.json',{'id':c['id'],'sha256':c['sha256'],'slide':slide,'copy_mode':'native_slide_copy','original_modified':False})
    return result
