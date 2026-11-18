"""Run real template adapters with a labelled synthetic manuscript; no model calls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from reproproof.formatting_agent import format_manuscript
from reproproof.template_registry import IDS

SAMPLE={'title':'Evidence-Preserving Manuscript Template Integration','authors':['Synthetic Test Author'],
 'language':'en','abstract':'This synthetic acceptance fixture checks template conversion. It is not a scientific finding or a submission-ready paper.',
 'sections':[{'heading':'Methods','paragraphs':['A fixed structured manuscript is exported into publisher styles. No research claim is inferred from successful compilation.']},
 {'heading':'Results','paragraphs':['Synthetic regression sentinels: mean win rate 2/3 and best-value win rate 1/3. E1 records an infeasible schedule: M0, operations J0O1 and J1O2, interval [21, 22]. These identifiers are test data, not a newly verified experiment.']},
 {'heading':'Limitations','paragraphs':['This fixture does not establish venue compliance. Authors must review metadata, anonymous text, affiliations and submission rules.']}],
 'references':[],'figures':[],'tables':[{'caption':'Synthetic conversion sentinels','headers':['Measure','Value'],
    'rows':[['Mean win rate','2/3'],['Best-value win rate','1/3']],'section':'Results'}]}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True)
 parser.add_argument('--template',nargs='+',choices=IDS,default=list(IDS));args=parser.parse_args()
 out=args.out.resolve();source=out/'writing-template-fixture';source.mkdir(parents=True,exist_ok=True)
 (source/'manuscript.json').write_text(json.dumps(SAMPLE,indent=2),encoding='utf-8')
 (source/'writing-result.json').write_text(json.dumps({'private_input':True,'synthetic_fixture':True}),encoding='utf-8')
 def run(name):
  started=time.monotonic()
  r=format_manuscript('Use the selected publisher template.',source,out,template_id=name)
  r['elapsed_seconds']=round(time.monotonic()-started,2)
  print(json.dumps({'template':name,'status':r['status'],'seconds':r['elapsed_seconds'],'report':r['report'],'answer':r['answer']},ensure_ascii=False),flush=True)
  return r
 with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(run,args.template))
 (out/'template-acceptance.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
 return int(any(r['status']=='blocked' for r in results))

if __name__=='__main__':raise SystemExit(main())
