"""Same fixture tasks, preserved old entry versus current pipeline. No model calls."""
import argparse
import copy
import importlib.util
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.paper_figures.runner import run_figure,load_request
from reproproof.paper_figures.data import load_data,prepare_panels
from reproproof.paper_figures.contracts import save,digest


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--baseline',type=Path,default=ROOT/'runs/paper-plot-baseline-20261118/reproproof/figures.py');parser.add_argument('--out',type=Path,default=ROOT/'runs/paper-figure-comparison');a=parser.parse_args();a.out.mkdir(parents=True,exist_ok=True)
    spec=importlib.util.spec_from_file_location('reproproof._plotbaseline',a.baseline);old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    req=load_request(ROOT/'examples/paper_figures/statistics-request.json');req['style'].update(width_inches=6.8,height_inches=3.8,legend='below',wspace=.1,hspace=.2)
    tasks=[(p['kind'],[p]) for p in req['panels']]+[('multipanel',req['panels'][:3])];results=[]
    from matplotlib.figure import Figure
    from matplotlib.container import BarContainer
    def observe(fig,kind):
        fig.canvas.draw();ax=fig.axes[0];renderer=fig.canvas.get_renderer();series=[];problems=[]
        if kind=='line':series=[{'label':p.get_label(),'x':list(map(float,p.get_xdata())),'y':list(map(float,p.get_ydata()))} for p in ax.lines if not p.get_label().startswith('_')]
        elif kind=='scatter':series=[{'label':p.get_label(),'x':p.get_offsets()[:,0].tolist(),'y':p.get_offsets()[:,1].tolist()} for p in ax.collections]
        elif kind=='bar':series=[{'label':p.get_label(),'y':[float(v.get_height()) for v in p.patches]} for p in ax.containers if isinstance(p,BarContainer)]
        legend=ax.get_legend()
        if legend:
            box=legend.get_window_extent(renderer)
            for s in series:
                if s.get('x') and any(box.contains(*v) for v in ax.transData.transform(list(zip(s['x'],s['y'])))):problems.append('legend_overlaps_data')
        return {'series':series,'layout_issues':problems,'comparison':'unscaled Artist data, label aligned; no DDS'}
    for name,panels in tasks:
        case=copy.deepcopy(req);case['panels']=panels
        if name=='multipanel':case['style'].update(height_inches=6)
        rows,overview=load_data(case['data_path']);expected,table,pending=prepare_panels(rows,overview,case)
        legacy={'kind':{'grouped_bar':'bar'}.get(name,name),'title':name,'series':[{'label':s['label'],'x':s['x'],'y':s['y']} for s in expected[0]['series']],
            'x_label':'x [step]','y_label':'value [score]','source_note':'Explicit interface test fixture, not experimental findings.'}
        observation={};savefig=Figure.savefig
        def capture(fig,*args,**kwargs):
            if not observation:observation.update(observe(fig,legacy['kind']))
            return savefig(fig,*args,**kwargs)
        before=time.monotonic()
        try:
            with patch.object(Figure,'savefig',capture):prior=old.create_plot(legacy,a.out/'baseline')
            actual={s['label']:s['y'] for s in observation['series']};wanted={s['label']:s['y'] for s in expected[0]['series']}
            prior.update(raw_values_consistent=actual==wanted,layout_issues=observation['layout_issues'])
        except (ValueError,OSError) as exc:prior={'status':'unsupported','reason':str(exc),'raw_values_consistent':None,'layout_issues':None}
        prior.update(elapsed_seconds=round(time.monotonic()-before,4),manual_edits=0,model_calls=0,cost_usd=0)
        save(a.out/(name+'-baseline-observed.json'),observation)
        before=time.monotonic();current=run_figure(case,a.out/'current');current.update(elapsed_seconds=round(time.monotonic()-before,4),model_calls=0,cost_usd=0,manual_edits=0)
        current['raw_values_consistent']=current.get('checks',{}).get('status')=='passed';current['layout_issues']=current.get('review',{}).get('issues')
        results.append({'task':name,'data_sha256':digest(case['data_path']),'baseline':prior,'current':current})
    summary={}
    for version,success in [('baseline','created'),('current','completed')]:
        done=[r[version] for r in results if r[version]['status']==success]
        summary[version]={'execution':f'{len(done)}/{len(results)}','raw_numeric_consistency_among_completed':f'{sum(r["raw_values_consistent"] for r in done)}/{len(done)}','layout_issues':sum(len(r['layout_issues'] or []) for r in done),'elapsed_seconds':round(sum(r[version]['elapsed_seconds'] for r in results),3),'model_calls':0,'cost_usd':0,'manual_edits_during_fixed_suite':0}
    report={'data_kind':'test_fixture','baseline_sha256':digest(a.baseline),'summary':summary,'tasks':results,'limitations':['Small deterministic interface suite, not upstream benchmark reproduction.','No user study: manual edits count records only interventions during this fixed automated suite.','Baseline unsupported tasks are not counted as numerical errors.','No inference of scientific correctness from visual similarity.']}
    save(a.out/'comparison.json',report);print(json.dumps({'summary':summary,'report':str(a.out/'comparison.json')},indent=2))
    return 0 if all(r['current']['status']=='completed' for r in results) else 1

if __name__=='__main__':raise SystemExit(main())
