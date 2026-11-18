"""Resolve locally generated manuscript records without crossing output roots."""
import hashlib
import json
from pathlib import Path


def _read(path):
    if path.stat().st_size>700_000:raise ValueError('文稿记录超出大小限制。')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def resolve_manuscript(source_run,out):
    root=Path(out).resolve();raw=Path(source_run)
    run=(raw if raw.is_absolute() else root/raw).resolve()
    if not run.is_relative_to(root) or not run.is_dir() or run==root:
        raise ValueError('请选择输出目录内已生成的文稿。')
    if any(p.startswith('clean-validation-') for p in run.relative_to(root).parts):
        raise ValueError('不能将验收复制目录作为待排版文稿。')
    candidates=[run/'manuscript.json',run/'manuscript-source.json']
    source=next((p for p in candidates if p.is_file()),None)
    if source is None:raise ValueError('该记录没有可编辑的结构化文稿。')
    if not source.resolve().is_relative_to(root):raise ValueError('文稿路径超出输出目录。')
    m=_read(source)
    if not isinstance(m,dict) or not isinstance(m.get('title'),str):raise ValueError('文稿结构无效。')
    for kind,key in (('figures','path'),('equations','image_path')):
        for item in m.get(kind,[]):
            if item.get(key):
                p=Path(item[key]).resolve()
                if not p.is_relative_to(root) or not p.is_file():raise ValueError('文稿图件必须来自本输出目录中的实际文件。')
    from .manuscript_export import validate_manuscript
    validate_manuscript(m)
    private=True
    # A nearer explicit privacy record wins; absent metadata is private.
    for parent in (run,*run.parents):
        if parent==root or not parent.is_relative_to(root):break
        found=False
        for name in ('formatting-result.json','writing-result.json','idea-snapshot.json'):
            p=parent/name
            if p.is_file():
                v=_read(p)
                if type(v.get('private_input')) is bool:private=v['private_input'];found=True;break
                if name=='idea-snapshot.json' and type(v.get('allow_remote')) is bool:private=not v['allow_remote'];found=True;break
        if found:break
    return {'id':run.relative_to(root).as_posix(),'run_dir':str(run),'source_path':str(source),
            'title':m['title'],'manuscript':m,'private_input':private,
            'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest()}


def list_manuscripts(out):
    root=Path(out).resolve();records=[]
    # Bounded known production layouts; never crawl copied workspaces or caches.
    paths=set()
    for pattern in ('writing-*/manuscript.json','agent-*/writing-*/manuscript.json',
                    'formatting-*/manuscript.json','agent-*/formatting-*/manuscript.json',
                    'writing-*/formatting-*/manuscript.json','agent-*/writing-*/formatting-*/manuscript.json'):
        paths.update(root.glob(pattern))
    for source in sorted(paths,key=lambda p:p.stat().st_mtime,reverse=True)[:100]:
        try:
            r=resolve_manuscript(source.parent,root)
            records.append({k:r[k] for k in ('id','title','private_input','source_path','run_dir')})
        except (OSError,ValueError,TypeError,KeyError):continue
    return records
