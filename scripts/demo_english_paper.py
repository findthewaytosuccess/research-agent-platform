"""Real Agent -> DeepSeek -> evidence gates -> publisher templates demo.

Uses only a selected public library record and newly executed synthetic recipes.
Credentials are read by the normal backend, never serialized.
"""
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.library import LiteratureLibrary
from reproproof.ideas import IdeaStore
from reproproof.reproduction_runner import run_recipe
from reproproof.agent import run_agent
from reproproof.formatting_agent import format_manuscript

def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--resume',type=Path);args=parser.parse_args()
    if args.resume:
        out=args.resume.resolve();idea=json.loads((out/'demo-idea.json').read_text(encoding='utf-8'))
        return generate(out,idea)
    out=ROOT/'runs'/('english-paper-'+uuid.uuid4().hex[:10]);out.mkdir()
    print('Output directory: '+str(out),flush=True)
    source=LiteratureLibrary(ROOT/'runs/library.sqlite').get('lib_8dcb99e0ed6324d4a9c869cc')
    if not source or not source.get('public'):raise ValueError('The selected public source is unavailable.')
    paper={k:source.get(k) for k in ['title','authors','year','doi','arxiv_id','url','abstract','access_level','content_sha256']}
    paper.update(provider='arxiv',public=True,text=Path(source['local_text_path']).read_text(encoding='utf-8'))
    library=LiteratureLibrary(out/'library.sqlite');library.ingest([paper],collection='Public optimizer reproduction')
    # Retrieval through the platform's own discovery/fetch tools, not fabricated bibliography.
    from reproproof.papers import discover_papers,fetch_paper
    try:
        discovery=discover_papers('ti:"Adam: A Method for Stochastic Optimization"',limit=2,providers=('arxiv',))
        (out/'discovery.json').write_text(json.dumps(discovery,ensure_ascii=False,indent=2),encoding='utf-8')
        for p in discovery.get('papers',[]):
            if p['title'].lower().strip()=='adam: a method for stochastic optimization':
                library.ingest([fetch_paper(p,out/'papers')],collection='Public optimizer reproduction')
    except Exception as exc:
        (out/'acquisition-note.txt').write_text(type(exc).__name__+': '+str(exc),encoding='utf-8')
    evidence=[]
    for steps in (3000,9000):
        r=run_recipe('adam_counterexample',out,parameters={'C':3.0,'alpha':0.5,'steps':steps})
        evidence.append(r.get('study_dir') or r.get('run_dir'))
        print('Experiment '+str(steps)+': '+str(r.get('status')),flush=True)
    if not all(evidence):raise ValueError('Experiment record path was not returned.')
    idea=IdeaStore(out/'ideas.sqlite').create({
        'title':'Gradient Memory in Adaptive Optimization A Bounded Reproduction Study',
        'language':'en','authors':[],'allow_remote':True,'status':'tested',
        'research_question':'How can a reproducible finite-horizon comparison isolate the role of maximum second-moment memory in a specified periodic-gradient counterexample?',
        'motivation':'Examine the distinction between an analytic counterexample, a finite computational reproduction, and untested claims about neural-network training. The manuscript is an extended demonstration draft for layout inspection, not a claim of a novel optimizer.',
        'hypothesis':'Removing maximum second-moment memory is hypothesized to reproduce the corresponding Adam trajectory under this frozen deterministic construction. The finite records do not establish asymptotic convergence or population performance.',
        'proposed_method':'Discuss only the selected public literature and the attached independently verified records. Explain the period-three construction, projection, gradient memory, analysis-form algorithms without bias correction or epsilon, comparator and finite average regret. Distinguish the two executed finite budgets from future sensitivity analyses. Develop a detailed reproducibility protocol, methodological limitations, and falsification-oriented follow-up design. Write a substantial English research draft with distinct substantive sections and no invented references, author affiliations, neural-network results or statistical significance. Include explicit literature citations where supported. Do not duplicate the program-generated numerical results section.',
        'expected_contribution':'A bounded and auditable reproduction narrative with explicit distinctions between source claims, finite observations and future hypotheses.',
        'limitations':'Only one synthetic deterministic periodic-gradient construction; two selected computational budgets; no MNIST, CIFAR, GPU benchmark, general convergence proof, stochastic confidence intervals, or real-world generalization claims. Long-form explanation should develop these boundaries without inventing new data.',
        'citation_ids':[p['id'] for p in library.list()], 'evidence_paths':evidence})
    (out/'demo-idea.json').write_text(json.dumps(idea,ensure_ascii=False,indent=2),encoding='utf-8')
    return generate(out,idea)

def generate(out,idea):
    started=time.monotonic()
    result=run_agent('Please write an extended long-form English research manuscript from the selected idea and verified experiments, using the IEEE Transactions template. Aim for 3500 to 4500 words of substantive prose for multi-page layout inspection.',
        out,provider='deepseek',idea_id=idea['id'],intent_provider='offline',network=False,embedding='lexical',template_id='ieee-transactions',template_stage='final',
        progress=lambda e:print(e['node']+' '+e['status'],flush=True))
    writing=result.get('writing')
    if not writing:raise ValueError('The Agent did not complete the writing route: '+result.get('stop_reason',''))
    source_run=writing['study_dir'];m=json.loads((Path(source_run)/'manuscript.json').read_text(encoding='utf-8'))
    text=json.dumps(m,ensure_ascii=False)
    if re.search(r'[\u3400-\u9fff]',text):raise ValueError('English manuscript still contains CJK text; inspect source before delivery.')
    word=format_manuscript('Convert this same English manuscript to the IEEE PES Word template, preserving all scientific content.',source_run,out,
        template_id='ieee-pes-word',template_stage='final',provider='offline')
    summary={'agent_result':result,'word_result':word,'elapsed_seconds':round(time.monotonic()-started,2),
        'body_word_count':len(re.findall(r"\b[\w'-]+\b",m['abstract']+' '+ ' '.join(p for s in m['sections'] for p in s['paragraphs']))),
        'scientific_scope':'Bounded synthetic optimizer reproduction; not a full-paper or neural-network experiment replication.'}
    (out/'demo-result.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'report':str(out/'demo-result.json'),'words':summary['body_word_count'],'latex_status':writing['status'],'word_status':word['status']},ensure_ascii=False),flush=True)

if __name__=='__main__':main()
