"""Generate explicitly labelled interface fixtures, never experimental findings."""
import csv
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def build(folder=None):
    folder=Path(folder or ROOT/'examples/paper_figures');folder.mkdir(parents=True,exist_ok=True)
    def save(name,value):(folder/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    def csvfile(name,rows):
        with (folder/name).open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    rows=[];planned=[]
    # I1: candidate 95 < min(means)=99, but > min(best)=90.
    for i,(regime,size,candidate,baseline) in enumerate([('Light','Small',95,[90]+[100]*9),('Light','Small',100,[100]*10),('Light','Small',105,[100]*10),('Heavy','Large',99,[100]*10),('Heavy','Large',99,[100]*10),('Heavy','Large',None,[])],1):
        planned.append({'instance_id':'I'+str(i),'assembly_regime':regime,'size_group':size})
        for method,values in [('DF-Former',[candidate] if candidate else []),*[(m,[v+j*10 for v in baseline]) for j,m in enumerate(['HCCE','HHMA-fixed','EDMBO','PBIGA-fixed'])]]:
            if i==5 and method=='HHMA-fixed':values=values[:-1]
            for seed,value in enumerate(values):rows.append({'instance_id':'I'+str(i),'assembly_regime':regime,'size_group':size,'algorithm':method,'seed':seed,'makespan':value})
    csvfile('df-test-fixture.csv',rows)
    save('df-request.json',{'kind':'statistical','data_path':'df-test-fixture.csv','data_kind':'test_fixture','units':{'makespan':'time units'},'statistics':{'mode':'df_former','number_type':'integer','planned_instances':planned},'df_rule':'mean','style':{'font_family':'Times New Roman','height_inches':3.6,'legend':'outside'}})
    rows=[{'algorithm':algorithm,'x':x,'seed':seed,'value':offset+x*2+seed} for algorithm,offset in [('A',2),('B',10)] for x in (1,2,3) for seed in (0,1,2)]
    csvfile('statistics-test-fixture.csv',rows)
    error={'type':'sem','ddof':1,'repeat_key':'seed','basis':'seeds'}
    panels=[{'id':kind,'kind':kind,'x':'x','y':'value','series':'algorithm','unit':'score','x_unit':'step','number_type':'float','tolerance':{'atol':1e-10,'rtol':1e-10},'aggregate':'mean',**({'error':error} if kind=='band' else {})} for kind in ('line','grouped_bar','scatter','box','heatmap','band')]
    save('statistics-request.json',{'kind':'statistical','data_path':'statistics-test-fixture.csv','data_kind':'test_fixture','panels':panels,'style':{'font_family':'Times New Roman','width_inches':10,'height_inches':8,'columns':2,'legend':'outside'}})
    (folder/'method.md').write_text('''# Deterministic paper-figure pipeline

This is the implemented ReproProof plotting workflow, not a claim about an unprovided research method. Each module names a source-grounded step in reproproof/paper_figures.

[input] Frozen data | group=Analysis | ports=in,out
[stats] Explicit statistics | group=Analysis | ports=in,out
[draw] Deterministic rendering | group=Rendering | ports=in,out
[check] Independent checks | group=Rendering | ports=in,out
[publish] Validated exports | group=Publication | ports=in,out

input.out -> stats.in : rows
stats.out -> draw.in : table
draw.out -> check.in : artists
check.out -> publish.in : passed

The source hashes, semantic identities, formulas, arrays, editable graph and export files are retained. A failed check stops publication and preserves the previous version.
''',encoding='utf-8')
    save('method-request.json',{'kind':'method','method_path':'method.md','data_kind':'documented_software_workflow','provider':'offline','style':{'font_family':'Times New Roman','width_inches':6.8,'height_inches':5,'columns':3},'caption':{'text':'Deterministic paper-figure workflow. Directed connections are grounded in the accompanying method description; publication requires independent checks.'}})
    return folder

if __name__=='__main__':print(build())
