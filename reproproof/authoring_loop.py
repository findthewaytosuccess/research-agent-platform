"""Bounded, restartable generation/validation loop shared by manuscript stages."""
import copy
import hashlib
import json
from pathlib import Path
import re
import time
import uuid

POLICY_VERSION='authoring-loop-v2'

def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest()

def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)

def diagnostic(exc):
    text=str(exc)
    code=getattr(exc,'code',None)
    if not code:
        code=('evidence' if re.search(r'证据|引文|数值|observation|source|prior work|empirical',text,re.I)
              else 'length' if re.search(r'words|篇幅|字数|too (?:short|long)',text,re.I) else 'schema')
    return {'code':code,'message':text,'action':
        'repair_only_failed_unit' if code in {'schema','length','evidence','invalid_json'} else 'stop_and_report_blocker'}

class LoopBlocked(ValueError):pass

class ValidatedLoop:
    def __init__(self,dest,context,respond,*,event=None,max_calls=18,max_attempts=2):
        self.dest=Path(dest);self.respond=respond;self.event=event;self.max_calls=max_calls;self.max_attempts=max_attempts
        model_identity={k:getattr(respond,k,None) if isinstance(getattr(respond,k,None),str) else None for k in ('model','provider')}
        self.context_hash=fingerprint({'policy':POLICY_VERSION,'context':context,'model_identity':model_identity})
        self.state={'policy':POLICY_VERSION,'context_hash':self.context_hash,'status':'running','fresh_calls':0,'reused_units':0,
                    'max_calls':max_calls,'max_attempts_per_unit':max_attempts,'units':{}}
        scope=self.dest.parent.parent if self.dest.parent.name.startswith('agent-') else self.dest.parent
        self.previous=[]
        candidates=list(scope.glob('agent-*/writing-*/writing-loop.json'))+list(scope.glob('writing-*/writing-loop.json'))
        for p in sorted(candidates,key=lambda p:p.stat().st_mtime,reverse=True)[:60]:
            if p.parent==self.dest or not p.resolve().is_relative_to(scope.resolve()):continue
            try:
                old=json.loads(p.read_text(encoding='utf-8'))
                if old.get('context_hash')==self.context_hash and old.get('policy')==POLICY_VERSION:self.previous.append((p,old))
            except (OSError,ValueError):continue
        self.persist()

    def persist(self):save(self.dest/'writing-loop.json',self.state)

    def notify(self,unit,status,**details):
        if self.event:self.event('draft_unit',status,unit=unit,**details)

    def run(self,unit,messages,validate,*,depends_on=None):
        signature=fingerprint({'messages':messages,'depends_on':depends_on})
        for p,previous in self.previous:
            old=previous.get('units',{}).get(unit,{})
            if old.get('status')!='validated' or old.get('signature')!=signature:continue
            try:
                result=copy.deepcopy(old['result'])
                if fingerprint(result)!=old['result_sha256']:continue
                result=validate(result)
            except (ValueError,KeyError,TypeError):continue
            self.state['units'][unit]={'status':'validated','signature':signature,'result':result,'result_sha256':fingerprint(result),
                'reused_from':str(p),'attempts':[]}
            self.state['reused_units']+=1;self.persist();self.notify(unit,'reused');return result
        row={'status':'running','signature':signature,'attempts':[]};self.state['units'][unit]=row;self.persist()
        conversation=copy.deepcopy(messages)
        for attempt in range(self.max_attempts):
            if self.state['fresh_calls']>=self.max_calls:
                row['status']='blocked';row['reason']='model_call_budget_exhausted';self.state['status']='blocked';self.persist()
                raise LoopBlocked('写作调用预算已耗尽；已通过的章节保留，可在同一idea与证据下继续。')
            self.state['fresh_calls']+=1
            item={'attempt':attempt+1,'status':'calling'};row['attempts'].append(item);self.persist();started=time.monotonic()
            self.notify(unit,'running',attempt=attempt+1)
            raw=None
            try:
                raw=self.respond(conversation);item['response']=raw
                result=validate(copy.deepcopy(raw))
            except Exception as exc:
                item.update(status='rejected',diagnostic=diagnostic(exc),elapsed_seconds=time.monotonic()-started)
                self.persist()
                repairable=item['diagnostic']['action']=='repair_only_failed_unit' and isinstance(exc,ValueError)
                if not repairable or attempt+1==self.max_attempts:
                    row['status']='blocked';self.state['status']='blocked';self.persist();self.notify(unit,'blocked',diagnostic=item['diagnostic'])
                    raise LoopBlocked(f"{unit}: {exc}") from exc
                if raw is not None:conversation.append({'role':'assistant','content':json.dumps(raw,ensure_ascii=False)})
                conversation.append({'role':'user','content':'Return corrected JSON for this unit only. '+json.dumps(item['diagnostic'],ensure_ascii=False)+
                    ' Do not relabel unsupported factual claims as proposals. Do not invent evidence. Preserve the required JSON schema.'})
                self.notify(unit,'repairing',diagnostic=item['diagnostic']);continue
            item.update(status='validated',elapsed_seconds=time.monotonic()-started)
            if isinstance(getattr(self.respond,'calls',None),list) and self.respond.calls:
                last=self.respond.calls[-1]
                item['model_call']={k:last[k] for k in ('call_id','model','request_sha256','status') if k in last}
            row.update(status='validated',result=result,result_sha256=fingerprint(result))
            self.persist();self.notify(unit,'validated');return result

    def complete(self):
        self.state['status']='validated';self.persist()

def outline(language):
    # Domain-neutral roles; the model specializes content using the frozen idea.
    return (['引言与研究范围','相关研究与证据边界','研究假设与方法依据','方法与实验设计',
             '评价指标与独立核验','解释框架与替代解释','局限与敏感性分析','讨论与后续研究'] if language=='zh' else
            ['Introduction and Research Scope','Related Work and Evidence Boundaries','Research Hypotheses and Methodological Rationale',
             'Methods and Experimental Design','Evaluation and Independent Verification','Interpretation and Alternative Explanations',
             'Limitations and Sensitivity Analyses','Discussion and Future Research'])
