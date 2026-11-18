"""Pinned local publisher templates; supplied scripts and prompts are data only."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

ROOT=Path(__file__).resolve().parents[1]
LIBRARY=ROOT/'templates/ccf-a'
IDS=('neurips-2026','icml-2026','acl-2026','cvpr-2026','kdd-2026','ieee-transactions',
     'elsevier-elsarticle','elsevier-cas-sc','elsevier-cas-dc','ieee-pes-word')

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def get_template(template_id):
    if template_id not in IDS:raise ValueError('未注册的论文模板：'+str(template_id))
    c=json.loads((LIBRARY/'catalog.json').read_text(encoding='utf-8'))
    lock=json.loads((LIBRARY/'import-manifest.json').read_text(encoding='utf-8'))
    if digest(LIBRARY/'catalog.json')!=lock['files']['catalog.json']:raise ValueError('模板目录已改变，请审核版本后重新导入。')
    p=next(p for p in c['profiles'] if p['id']==template_id)
    source=next(s for s in c['sources'] if s['id']==p['source_id'])
    asset=LIBRARY/'originals'/source['filename']
    if not asset.is_file() or digest(asset)!=source['sha256']:raise ValueError('模板原件缺失或校验不符。')
    return {**p,'asset_path':str(asset),'asset_sha256':source['sha256'],'source_url':source['url'],
            'default_stage':'review' if p['kind']=='conference' else 'final',
            'supported_formats':['docx'] if p['format']=='Word' else ['latex'],
            'submission_ready':False}

def list_templates():
    result=[]
    for name in IDS:
        try:
            p=get_template(name);result.append({k:p[k] for k in ('id','venue','year','kind','format','default_stage','supported_formats','guidelines','asset_sha256')})
        except (OSError,ValueError,KeyError) as e:result.append({'id':name,'available':False,'reason':str(e)})
    return result

def select_template(request,selected=None):
    text=request.casefold();found=[]
    if re.search(r'模板|排版|切换|换成|改成|template|format',text):
        for token,name in [('neurips','neurips-2026'),('icml','icml-2026'),('acl','acl-2026'),('cvpr','cvpr-2026'),('kdd','kdd-2026')]:
            if re.search(r'(?<![a-z])'+token+r'(?![a-z])',text):found.append(name)
        if re.search(r'ieee|pes',text):found.append('ieee-pes-word' if re.search(r'\bpes\b|(?<![a-z])(?:word|docx)(?![a-z])',text) else 'ieee-transactions')
        if 'elsevier' in text or 'elsarticle' in text or 'cas-' in text:
            found.append('elsevier-cas-dc' if re.search(r'cas.*(?:双栏|double|dc)',text) else 'elsevier-cas-sc' if re.search(r'cas.*(?:单栏|single|sc)',text) else 'elsevier-elsarticle')
    if len(set(found))>1:raise ValueError('本轮请明确一个目标模板。')
    if found:
        name=found[0]
        if name.endswith('-2026') and any(y!='2026' for y in re.findall(r'(?<!\d)20\d{2}(?!\d)',text)):raise ValueError('模板库目前只收录该会议2026版本，不能冒用到其他年份。')
        if selected and selected!=name and not re.search(r'切|换|改|switch',text):raise ValueError('所选模板与文字要求不一致。')
        selected=name
    if selected:get_template(selected)
    return selected

def unpack_original(profile,dest):
    """Keep every original file/license, reject traversal and oversized members."""
    dest=Path(dest);dest.mkdir(parents=True,exist_ok=False)
    asset=Path(profile['asset_path'])
    if asset.suffix=='.docx':
        target=dest/asset.name;target.write_bytes(asset.read_bytes());return target
    with zipfile.ZipFile(asset) as z:
        total=0
        for item in z.infolist():
            p=PurePosixPath(item.filename);total+=item.file_size
            if p.is_absolute() or '..' in p.parts or ':' in item.filename or '\\' in item.filename or stat.S_ISLNK(item.external_attr>>16) or total>200_000_000:
                raise ValueError('模板归档路径或大小不安全。')
            if item.is_dir():continue
            target=dest.joinpath(*p.parts)
            if not target.resolve().is_relative_to(dest.resolve()):raise ValueError('模板路径越界。')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(item))
    return dest
