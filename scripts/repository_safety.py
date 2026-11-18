"""Read-only, redacted preflight of the proposed source set or real Git index.

No Git init/add/commit/network operations. Archive members are read, never extracted.
This bounded heuristic is a release gate and review aid, not proof of absence of secrets.
"""
import argparse
from collections import defaultdict
import fnmatch
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
RULES=[
    ('provider_token',re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,255}|github_pat_[A-Za-z0-9_]{30,255}|sk-[A-Za-z0-9_-]{20,255}|xox[baprs]-[A-Za-z0-9-]{20,255}|AKIA[0-9A-Z]{16})\b')),
    ('private_key',re.compile(r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----')),
    ('credential_url',re.compile(r'\b[a-z][a-z0-9+.-]{1,15}://[^/\s:@"\']+:[^/\s@"\']+@',re.I)),
    ('jwt',re.compile(r'\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{16,}\b')),
]
ASSIGN=re.compile(r'''(?i)["']?([A-Za-z_][A-Za-z0-9_-]{0,64}(?:key|secret|password|passwd|token|cookie|authorization)|password|passwd|token|cookie|authorization)["']?\s*[:=]\s*(["'])([^"'\r\n]{1,300})\2''')
UNQUOTED=re.compile(r'''(?im)^[ \t]*([A-Za-z_][A-Za-z0-9_-]{0,64}(?:key|secret|password|passwd|token|cookie)|password|passwd|token)[ \t]*[:=][ \t]*([^\s#"'][^\r\n#]{0,299})''')
INFRA=re.compile(r'\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b')
SAFE_VALUES={'','none','null','true','false','auto','offline','local','deepseek','bearer','authorization','api_key','apikey','password','token','secret','not-a-real-key','test-key','test-token','fake-key','fake-token','test-secret','sentinel-key'}
TEXT={'.py','.md','.txt','.json','.jsonl','.csv','.tsv','.toml','.yaml','.yml','.ini','.cfg','.conf','.sh','.ps1','.js','.ts','.html','.css','.tex','.bib','.cls','.sty','.dtx','.ins','.xml','.rels','.svg','.drawio','.log','.in','.example'}
MEDIA={'.png','.jpg','.jpeg','.gif','.webp','.ico','.woff','.woff2','.ttf','.otf','.eps','.wmf','.emf'}
MAX_BYTES=100*1024*1024

def git(args,root):
    return subprocess.run(['git','-C',str(root),*args],capture_output=True,timeout=60)

def pattern_regex(pattern):
    """Supported .gitignore subset: literals, *, ?, ** and anchored directories.

    Unsupported character classes fail rather than silently widening the proposal.
    Real indexed/tracked scans always use Git's own file enumeration.
    """
    if '\\' in pattern:raise ValueError('Pre-init matcher does not support escaped patterns: '+pattern)
    result='';i=0
    while i<len(pattern):
        if pattern[i:i+3]=='**/':result+='(?:.*/)?';i+=3
        elif pattern[i:i+2]=='**':result+='.*';i+=2
        elif pattern[i]=='[':
            end=pattern.find(']',i+1);body=pattern[i+1:end]
            if end<0 or not re.fullmatch(r'!?[A-Za-z0-9_-]+',body):raise ValueError('Unsupported character class: '+pattern)
            result+='['+('^'+body[1:] if body.startswith('!') else body)+']';i=end+1
        elif pattern[i]=='*':result+='[^/]*';i+=1
        elif pattern[i]=='?':result+='[^/]';i+=1
        else:result+=re.escape(pattern[i]);i+=1
    return re.compile('^'+result+'$')

def ignore_rules(root):
    result=[]
    for line in (root/'.gitignore').read_text(encoding='utf-8-sig').splitlines():
        line=line.strip()
        if not line or line.startswith('#'):continue
        negative=line.startswith('!');value=line[1:] if negative else line
        directory=value.endswith('/');anchored=value.startswith('/');value=value.strip('/')
        result.append((line,negative,directory,anchored or '/' in value,pattern_regex(value)))
    return result

def _ignored_leaf(path,rules):
    parts=path.split('/');matched=None
    for original,negative,directory,anchored,pattern in rules:
        values=['/'.join(parts[:i]) for i in range(1,len(parts)+1)] if anchored else parts
        if any(pattern.fullmatch(value) for value in (values[:-1] if directory else values)):
            matched=None if negative else original
    return matched

def ignored(path,rules):
    # Git cannot re-include a file while an ancestor directory remains excluded.
    # In particular !.env.example must not expose copies under runs/ or output/.
    parts=path.split('/')
    for i in range(1,len(parts)):
        parent_reason=_ignored_leaf('/'.join(parts[:i])+'/__ignore_probe__',rules)
        if parent_reason:return parent_reason
    return _ignored_leaf(path,rules)

def safe_literal(value,path):
    text=value.strip().lower()
    if text in SAFE_VALUES or re.fullmatch(r'[A-Z][A-Z0-9_]*',value):return True
    if value.startswith(('$','{','<','--')):return True
    if any(x in text for x in ('replace-with','your-api','your_token','example.com','example.invalid')):return True
    # Test doubles and documentation snippets are reviewed separately, not blanket exemptions.
    if path.startswith(('tests/','docs/','.env.example','mcp.')) and any(x in text for x in ('fake','dummy','test','example','not-a-real','sentinel','classified')):return True
    return False

class Audit:
    def __init__(self,root):
        self.root=root;self.findings=[];self.coverage=defaultdict(int);self.entries=[];self.file_hashes={};self.seen_content=set()
        self.known=[(k,v) for k,v in os.environ.items() if re.search(r'KEY|TOKEN|SECRET|PASSWORD|COOKIE|CREDENTIAL',k,re.I) and len(v)>=8 and v.strip()]
    def finding(self,path,rule,line=None,severity='block',**detail):
        self.findings.append({'path':path,'rule':rule,'line':line,'severity':severity,**detail})
    def text(self,name,text):
        self.coverage['text_units']+=1
        for env,value in self.known:
            if value in text:self.finding(name,'matches_secret_environment_variable',text[:text.index(value)].count('\n')+1,variable=env)
        for rule,pattern in RULES:
            for match in pattern.finditer(text):
                if not safe_literal(match.group(),name):self.finding(name,rule,text[:match.start()].count('\n')+1)
        for match in ASSIGN.finditer(text):
            value=match[3]
            if safe_literal(value,name):continue
            # Structural schema keys and credential variable references are not credentials.
            if match[1].lower() in {'repeat_key','group_key','x_key','cache_key','key','source_key','point_key','active_key'}:continue
            if match[1]=='HF_HUB_DISABLE_IMPLICIT_TOKEN' and value in {'0','1'}:continue
            if re.fullmatch(r'[a-z_]+',value) and 'password' not in match[1].lower():continue
            self.finding(name,'literal_credential_candidate',text[:match.start()].count('\n')+1,severity='review',field=match[1])
        if INFRA.search(text):self.finding(name,'private_network_address',text[:INFRA.search(text).start()].count('\n')+1,severity='review')
        if Path(name).suffix.lower() in {'.env','.yml','.yaml','.toml','.ini','.conf','.cfg','.example'} or Path(name).name=='.env':
            for match in UNQUOTED.finditer(text):
                if not safe_literal(match[2].strip(),name):self.finding(name,'unquoted_credential_candidate',text[:match.start()].count('\n')+1,severity='review',field=match[1])
        if name.endswith('.json'):
            try:
                obj=json.loads(text)
                if isinstance(obj,dict) and obj.get('cookies') and 'origins' in obj:self.finding(name,'browser_storage_state')
                if isinstance(obj,dict) and obj.get('type')=='service_account' and obj.get('private_key'):self.finding(name,'service_account_key')
            except ValueError:pass
    def blob(self,name,data,depth=0):
        ext=Path(name).suffix.lower()
        if depth==0:self.file_hashes[name]=hashlib.sha256(data).hexdigest();self.seen_content.add(self.file_hashes[name])
        if len(data)>MAX_BYTES:self.finding(name,'file_too_large');return
        if ext in {'.zip','.docx','.pptx','.vsdx','.xlsx','.whl'}:
            if depth>2:self.finding(name,'archive_depth_unreviewed');return
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    members=z.infolist()
                    if len(members)>12000 or sum(m.file_size for m in members)>200*1024*1024:self.finding(name,'archive_expansion_unreviewed');return
                    for m in members:
                        if m.is_dir():continue
                        child=name+'!'+m.filename
                        if m.flag_bits&1:self.finding(child,'encrypted_archive_member');continue
                        if m.filename.lower().endswith(('vbaproject.bin','.exe','.dll','.pfx','.pem','.key')):self.finding(child,'executable_or_credential_archive_member');continue
                        self.blob(child,z.read(m),depth+1)
                    self.coverage['archives']+=1
            except (OSError,ValueError,zipfile.BadZipFile) as exc:self.finding(name,'unreadable_archive',error=type(exc).__name__)
        elif ext=='.pdf':
            try:
                from pypdf import PdfReader
                pdf=PdfReader(io.BytesIO(data));self.text(name,'\n'.join(p.extract_text() or '' for p in pdf.pages));self.text(name+'#metadata',str(pdf.metadata or {}));self.coverage['pdfs']+=1
            except Exception as exc:self.finding(name,'pdf_requires_manual_review',severity='review',error=type(exc).__name__)
        elif ext in MEDIA:
            self.coverage['media_metadata_only']+=1
            # Search printable metadata without claiming OCR of raster figures.
            self.text(name+'#printable-metadata','\n'.join(x.decode('ascii') for x in re.findall(rb'[\x20-\x7e]{16,}',data)))
            if ext in {'.wmf','.emf'}:
                for codec in ('utf-16le','utf-16be'):self.text(name+'#'+codec,data.decode(codec,errors='ignore'))
        elif data.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
            self.coverage['ole_static_strings']+=1
            self.text(name+'#ascii','\n'.join(x.decode('ascii') for x in re.findall(rb'[\x20-\x7e]{8,}',data)))
            for codec in ('utf-16le','utf-16be'):self.text(name+'#'+codec,data.decode(codec,errors='ignore'))
            self.finding(name,'ole_object_requires_review',severity='review')
        else:
            if b'\x00' in data[:8192]:self.finding(name,'unknown_binary_requires_review',severity='review');return
            try:self.text(name,data.decode('utf-8-sig'))
            except UnicodeError:
                try:self.text(name,data.decode('cp1252'));self.coverage['legacy_text_encoding']+=1
                except UnicodeError:self.finding(name,'unreadable_text',severity='review')
    def files(self,paths,index=False):
        for number,relative in enumerate(paths,1):
            if getattr(self,'progress',None):
                self.progress.write_text(json.dumps({'phase':'scan','file':relative,'number':number,'total':len(paths)}),encoding='utf-8')
            path=self.root/relative
            if path.is_symlink():self.finding(relative,'symlink_requires_review');continue
            if getattr(self,'check_ignored',False) and ignored(relative,ignore_rules(self.root)):
                self.finding(relative,'tracked_runtime_or_sensitive_path')
            data=git(['show',':'+relative],self.root).stdout if index else path.read_bytes()
            self.entries.append({'path':relative,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
            if len(data)>=50*1024*1024:self.finding(relative,'large_git_blob',severity='review',bytes=len(data))
            self.blob(relative,data)

    def apply_reviews(self):
        reviewed=[];unresolved=[];path=self.root/'.github/security-review.json'
        decisions=json.loads(path.read_text(encoding='utf-8')).get('files',[]) if path.is_file() else []
        permissible={'literal_credential_candidate','credential_url','private_network_address','ole_object_requires_review','unknown_binary_requires_review'}
        for item in self.findings:
            outer=item['path'].split('!',1)[0].split('#',1)[0];logical=re.sub(r'^history/[a-f0-9]{12}/','',outer)
            decision=next((d for d in decisions if d['path']==logical and d['sha256']==self.file_hashes.get(outer) and item['rule'] in d['allowed_rules'] and item['rule'] in permissible),None)
            if decision:reviewed.append({**item,'review_reason':decision['reason']})
            else:unresolved.append(item)
        self.findings=unresolved
        return reviewed

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--out',type=Path,default=ROOT/'runs/github-preflight');p.add_argument('--staged',action='store_true');p.add_argument('--tracked',action='store_true');p.add_argument('--history',action='store_true');a=p.parse_args();root=a.root.resolve();a.out.mkdir(parents=True,exist_ok=True)
    initialized=git(['rev-parse','--show-toplevel'],root).returncode==0
    rules=ignore_rules(root);paths=[];excluded=[];inventory=defaultdict(lambda:{'files':0,'bytes':0});links=[]
    if a.staged or a.tracked:
        if not initialized:raise SystemExit('Git is not initialized; no index was created.')
        command=['diff','--cached','--name-only','--diff-filter=ACMR','-z'] if a.staged else ['ls-files','-z']
        paths=[x for x in git(command,root).stdout.decode('utf-8').split('\0') if x]
    else:
        for base,dirs,files in os.walk(root,followlinks=False):
            dirs[:]=[d for d in dirs if d!='.git']
            for d in list(dirs):
                if Path(base,d).is_symlink():links.append(str(Path(base,d).relative_to(root)));dirs.remove(d)
            for name in files:
                path=Path(base,name);relative=path.relative_to(root).as_posix()
                try:size=path.stat().st_size
                except OSError:links.append(relative);continue
                first=relative.split('/')[0] if '/' in relative else '<root>';inventory[first]['files']+=1;inventory[first]['bytes']+=size
                reason=ignored(relative,rules)
                if reason:excluded.append({'path':relative,'reason':reason,'bytes':size})
                else:paths.append(relative)
    audit=Audit(root);audit.progress=a.out/'progress.json';audit.check_ignored=a.staged or a.tracked;audit.files(sorted(paths),index=a.staged)
    history={'status':'not_applicable_no_git_history'}
    if initialized and a.history:
        refs=git(['rev-list','--all','--objects'],root)
        count=0
        for row in refs.stdout.decode('utf-8',errors='replace').splitlines():
            oid,_,path=row.partition(' ')
            if git(['cat-file','-t',oid],root).stdout.strip()!=b'blob':continue
            result=git(['cat-file','blob',oid],root)
            if hashlib.sha256(result.stdout).hexdigest() not in audit.seen_content:audit.blob('history/'+oid[:12]+'/'+path,result.stdout)
            count+=1
        history={'status':'scanned_all_reachable_blobs','blobs':count}
    for link in links:audit.finding(link,'unreadable_or_linked_path',severity='review')
    reviewed=audit.apply_reviews()
    report={'root':str(root),'git_initialized':initialized,'mode':'staged' if a.staged else 'tracked' if a.tracked else 'pre_init_proposal',
        'candidate_files':len(paths),'candidate_bytes':sum(x['bytes'] for x in audit.entries),'excluded_files':len(excluded),'directories':dict(inventory),
        'coverage':dict(audit.coverage),'history':history,'findings':audit.findings,'reviewed_findings':reviewed,'requires_review':bool(audit.findings),
        'limitations':['Heuristic static scan, not proof that arbitrary binary media has no sensitive pixels.','No excluded runtime file contents are read; they are inventoried only.','Pre-init ignore matching covers the controlled project rules; recheck the actual Git index after approval.','No credentials or matched values are printed or written to these reports.']}
    for name,value in [('scan.json',report),('candidate-files.json',audit.entries),('excluded-files.json',excluded)]:
        (a.out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('git_initialized','mode','candidate_files','candidate_bytes','excluded_files','coverage','history','findings','requires_review')},ensure_ascii=False,indent=2))
    return 1 if report['requires_review'] else 0

if __name__=='__main__':raise SystemExit(main())
