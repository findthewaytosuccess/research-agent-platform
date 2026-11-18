"""Public synthetic materials proposal: real Agent/model/export, then checkpoint reuse."""
import json
from pathlib import Path
import sys
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.ideas import IdeaStore
from reproproof.agent import run_agent

def main():
    out=ROOT/'runs'/('authoring-recovery-'+uuid.uuid4().hex[:10]);out.mkdir()
    idea=IdeaStore(out/'ideas.sqlite').create({'title':'A Proposed Study of Thermal Conductivity Under Controlled Temperature',
        'language':'en','allow_remote':True,'authors':[],'status':'planned',
        'research_question':'How could a future controlled study assess temperature dependence of a synthetic material specimen?',
        'hypothesis':'We propose to test whether temperature is associated with a repeatable change in thermal conductivity under fixed measurement conditions.',
        'proposed_method':'Design future repeated measurements, calibration checks, uncertainty reporting and a preregistered analysis. No experiment has been performed. No numerical result, citation or claim of novelty may be invented.',
        'limitations':'This is a public synthetic workflow test and a research proposal only; measurements and validation remain to be performed.'})
    question='Please write an English research proposal based on this idea, using the IEEE Transactions template. Distinguish planned work from results; no experiment has been performed.'
    results=[]
    print('Output: '+str(out),flush=True)
    for step in ('initial','resume'):
        r=run_agent(question,out,provider='deepseek',idea_id=idea['id'],network=False,embedding='lexical',intent_provider='offline',
                    writing_formats=('latex',),diagram_engine='none',template_id='ieee-transactions',
                    progress=lambda e:print(step+' '+e['node']+' '+e['status'],flush=True))
        child=r.get('writing',{});folder=Path(child.get('study_dir',r['study_dir']))
        loop=json.loads((folder/'writing-loop.json').read_text(encoding='utf-8')) if (folder/'writing-loop.json').exists() else {}
        results.append({'step':step,'status':r['status'],'graph':r.get('graph'),'study_dir':r['study_dir'],
            'fresh_calls':loop.get('fresh_calls'),'reused_units':loop.get('reused_units'),'paths':child.get('paths'),
            'preflight':str(folder/'writing-preflight.json'),'loop':str(folder/'writing-loop.json'),'audit':str(folder/'writing-model-calls.json')})
        if not child or child['status'] not in {'completed','needs_review'}:break
    passed=len(results)==2 and results[0]['fresh_calls']>0 and results[1]['fresh_calls']==0 and results[1]['reused_units']==1
    report={'passed':passed,'real_model':True,'synthetic_public_input':True,'results':results}
    (out/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':passed,'report':str(out/'acceptance.json')},ensure_ascii=False),flush=True)
    return 0 if passed else 1

if __name__=='__main__':raise SystemExit(main())
