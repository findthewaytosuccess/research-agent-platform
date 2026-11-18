"""File identity, explicit statistics, and per-point plot tables independent of rendering."""
import csv
import hashlib
import io
import json
import math
import re
from collections import defaultdict,Counter
from decimal import Decimal,InvalidOperation
from fractions import Fraction
from pathlib import Path
from statistics import mean,stdev
from .contracts import FigureFailure,digest,save

MISSING={'','na','n/a','null','none','nan','inf','-inf','infinity','-infinity'}
BASELINES=['HCCE','HHMA-fixed','EDMBO','PBIGA-fixed']

def number(value):
    if isinstance(value,bool):raise ValueError('Boolean is not a measurement')
    text=str(value).strip()
    if re.fullmatch(r'[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?',text):text=text.replace(',','')
    n=Decimal(text)
    if not n.is_finite():raise ValueError('Non-finite measurement')
    return n

def load_data(path,units=None):
    path=Path(path).resolve()
    if not path.is_file():raise FigureFailure('needs_data','Input file does not exist.',path=str(path))
    if path.stat().st_size>16*1024*1024:raise FigureFailure('data_error','Input exceeds 16 MiB.')
    try:
        frozen_bytes=path.read_bytes();raw=frozen_bytes.decode('utf-8-sig')
        if not raw.strip() or raw.strip().lower() in {'todo','tbd','placeholder','your data here'}:raise FigureFailure('needs_data','Input is empty or placeholder text.')
        if path.suffix.lower()=='.csv':
            reader=csv.DictReader(io.StringIO(raw),strict=True);headers=reader.fieldnames or [];rows=list(reader)
            if not headers or len(set(headers))!=len(headers) or any(None in row or None in row.values() for row in rows):raise ValueError('Malformed or duplicated CSV columns')
        elif path.suffix.lower()=='.json':
            obj=json.loads(raw);rows=obj['rows'] if isinstance(obj,dict) else obj
            if isinstance(obj,dict):units=units or obj.get('units',{})
            if not isinstance(rows,list) or not rows or not all(isinstance(r,dict) for r in rows):raise ValueError('JSON needs a nonempty rows array')
            headers=list(rows[0]);
            if any(set(r)!=set(headers) for r in rows):raise ValueError('JSON rows need the same columns')
        else:raise FigureFailure('unsupported_input','Supported measurement inputs are CSV and JSON rows; convert other formats explicitly.')
    except (OSError,ValueError,csv.Error,UnicodeError) as exc:
        if isinstance(exc,FigureFailure):raise
        raise FigureFailure('data_error','Cannot parse input: '+str(exc)) from exc
    if not rows:raise FigureFailure('needs_data','Input contains no measurements.')
    if len(rows)>100000:raise FigureFailure('data_error','Input exceeds 100000 rows.')
    columns={}
    for key in headers:
        vals=[r.get(key) for r in rows];missing=sum(v is None or str(v).strip().lower() in MISSING for v in vals);kind='integer'
        for v in vals:
            if v is None or str(v).strip().lower() in MISSING:continue
            try:
                n=number(v)
                if n!=n.to_integral_value():kind='float'
            except (ValueError,InvalidOperation):kind='string';break
        columns[key]={'type':kind,'unit':(units or {}).get(key),'missing':missing}
    return rows,{'path':str(path),'sha256':hashlib.sha256(frozen_bytes).hexdigest(),'format':path.suffix,'row_count':len(rows),'columns':columns,
                 'identity_columns':[k for k in headers if any(t in k.lower() for t in ('seed','instance','algorithm','method','repeat','regime','size'))]}

def tolerance(spec):
    kind=spec.get('number_type')
    if kind not in {'integer','float'}:raise FigureFailure('needs_definition','Declare number_type integer or float.')
    if kind=='integer':return {'number_type':'integer','atol':0,'rtol':0}
    t=spec.get('tolerance')
    if not isinstance(t,dict) or set(t)!={'atol','rtol'} or any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for v in t.values()):raise FigureFailure('needs_definition','Floating metrics require explicit nonnegative atol and rtol.')
    return {'number_type':'float',**t}

def prepare_panels(rows,overview,request):
    panels=[];pending=[];table=[]
    definitions=request.get('panels',[])
    if not isinstance(definitions,list) or not 1<=len(definitions)<=8:raise FigureFailure('needs_definition','Provide 1-8 panel definitions.')
    seen=set()
    for spec in definitions:
        table_start=len(table)
        try:
            pid=spec.get('id')
            if not isinstance(pid,str) or not pid or pid in seen:raise FigureFailure('invalid_spec','Panel IDs must be unique.')
            seen.add(pid);kind=spec.get('kind');x=spec.get('x');y=spec.get('y');series=spec.get('series')
            if kind not in {'line','grouped_bar','scatter','box','heatmap','band'}:raise FigureFailure('unsupported_artist','Unsupported panel kind.',panel=pid)
            for key in [x,y,*([series] if series else []),*spec.get('filter',{})]:
                if key not in overview['columns']:raise FigureFailure('needs_definition','Missing column: '+str(key))
            unit=spec.get('unit') or overview['columns'][y]['unit']
            if not unit:raise FigureFailure('needs_definition','Missing metric unit.',panel=pid,metric=y)
            if overview['columns'][y]['unit'] and unit!=overview['columns'][y]['unit']:raise FigureFailure('needs_definition','Metric unit conversion must be explicit before plotting.',panel=pid)
            if overview['columns'][x]['type']!='string' and not (spec.get('x_unit') or overview['columns'][x]['unit']):raise FigureFailure('needs_definition','Numeric horizontal axis unit is missing.',panel=pid)
            if spec.get('x_unit') and overview['columns'][x]['unit'] and spec['x_unit']!=overview['columns'][x]['unit']:raise FigureFailure('needs_definition','Horizontal unit conversion must be explicit.')
            tol=tolerance(spec)
            if overview['columns'][y]['type']=='string':raise FigureFailure('data_error','Metric column is not numeric.',panel=pid)
            selected=[(i,r) for i,r in enumerate(rows,1) if all(str(r[k])==str(v) for k,v in spec.get('filter',{}).items())]
            groups=defaultdict(list);excluded=[]
            for index,r in selected:
                if any(r.get(k) is None or str(r.get(k)).strip().lower() in MISSING for k in [x,y,*([series] if series else [])]):
                    excluded.append(index);continue
                n=number(r[y])
                if tol['number_type']=='integer' and n!=n.to_integral_value():raise FigureFailure('data_error','Noninteger value in integer metric.',row=index)
                if tol['number_type']=='integer' and Fraction(float(n))!=Fraction(n):raise FigureFailure('data_error','Integer cannot be represented exactly by the plotting backend.',row=index)
                groups[(str(r[series]) if series else spec.get('series_id',y),str(r[x]))].append((index,r,n))
            if excluded and spec.get('missing','reject')!='exclude':raise FigureFailure('needs_data','Metric/x/series values are missing.',panel=pid,rows=excluded)
            if not groups:raise FigureFailure('needs_data','Panel has no data after filtering.',panel=pid)
            reduce=spec.get('aggregate','none')
            if reduce not in {'none','mean','min','max'}:raise FigureFailure('needs_definition','Unsupported aggregation.',panel=pid)
            error=spec.get('error')
            if kind=='band' and not error:raise FigureFailure('needs_definition','Error-band definition is missing.')
            if error and (error.get('type') not in {'std','sem','ci95'} or type(error.get('ddof')) is not int or error.get('ddof')!=1 or not error.get('repeat_key') or error.get('basis') not in {'seeds','instances','measurements'}):
                raise FigureFailure('needs_definition','Error requires type, ddof=1, repeat_key and basis.')
            if error:
                error={**error,'formula':{'std':'sample standard deviation (n-1)','sem':'sample standard deviation / sqrt(n)','ci95':'normal approximation: mean +/- 1.96 * SEM; not a Student-t interval'}[error['type']]}
            series_values=[]
            for sid in sorted({k[0] for k in groups}):
                keys=[k[1] for k in groups if k[0]==sid]
                numeric=overview['columns'][x]['type']!='string'
                keys=sorted(keys,key=lambda k:number(k) if numeric else k)
                if spec.get('x_order') is not None:
                    order=list(map(str,spec['x_order']))
                    if len(set(order))!=len(order) or any(k not in order for k in keys):raise FigureFailure('needs_definition','x_order is incomplete or duplicated.')
                    keys=sorted(keys,key=order.index)
                values=[];counts=[];lower=[];upper=[];source_rows=[];samples=[]
                for key in keys:
                    records=groups[(sid,key)];nums=[Fraction(n) for _,_,n in records];n=len(nums)
                    if kind=='box':value=float(sum(nums)/n);samples.append([float(v) for v in nums])
                    elif reduce=='none':
                        if n!=1:raise FigureFailure('needs_definition','Multiple rows per semantic point require explicit aggregation.',panel=pid,series=sid,x=key)
                        value=float(nums[0])
                    else:value=float(sum(nums)/n if reduce=='mean' else min(nums) if reduce=='min' else max(nums))
                    if kind!='box' and reduce=='mean' and tol['number_type']=='integer' and (sum(nums)/n).denominator!=1:raise FigureFailure('needs_definition','Fractional aggregate needs an explicit floating-point plotting tolerance.')
                    if error:
                        repeat=error['repeat_key']
                        if repeat not in overview['columns']:raise FigureFailure('needs_definition','Repeat identity column is missing.')
                        identities=[str(r.get(repeat,'')) for _,r,_ in records]
                        if n<2 or len(set(identities))!=n or any(v.strip().lower() in MISSING for v in identities):raise FigureFailure('needs_repeats','Repeated independent identities are required for error estimates.',panel=pid,series=sid,x=key)
                        if reduce!='mean':raise FigureFailure('needs_definition','Error bounds require an explicit mean aggregation.')
                        sd=stdev([float(v) for v in nums]);width=sd if error['type']=='std' else sd/math.sqrt(n)
                        if error['type']=='ci95':width*=1.96
                        lower.append(value-width);upper.append(value+width)
                    values.append(value);counts.append(n);source_rows.append([i for i,_,_ in records])
                    table.append({'point_id':pid+'::'+sid+'::'+key,'panel_id':pid,'series_id':sid,'x_key':key,'metric':y,'unit':unit,'value':value,'n':n,
                        'lower':lower[-1] if error else None,'upper':upper[-1] if error else None,'source_rows':source_rows[-1],
                        'aggregation':reduce,'error_definition':error,'samples':samples[-1] if kind=='box' else None})
                series_values.append({'id':sid,'label':sid,'x_keys':keys,'point_ids':[pid+'::'+sid+'::'+key for key in keys],'x':[float(number(k)) for k in keys] if numeric else list(range(len(keys))),
                    'y':values,'n':counts,'lower':lower,'upper':upper,'samples':samples,'source_rows':source_rows})
            if kind in {'grouped_bar','heatmap','box'} and any(s['x_keys']!=series_values[0]['x_keys'] for s in series_values):raise FigureFailure('needs_data','Aligned categories are required; missing algorithm/category cells are not filled automatically.',panel=pid)
            if kind=='heatmap':
                for s in series_values:s['x']=list(range(len(s['x_keys'])))
            xunit=spec.get('x_unit',overview['columns'][x]['unit'] or 'category')
            xlabel=spec.get('x_label',x);ylabel=spec.get('y_label',y)
            if xunit!='category' and xunit not in xlabel:xlabel+=' ['+xunit+']'
            if unit not in ylabel:ylabel+=' ['+unit+']'
            panels.append({'id':pid,'kind':kind,'title':spec.get('title',pid),'x_label':xlabel,'y_label':ylabel,
                'metric':y,'unit':unit,'x_unit':spec.get('x_unit',overview['columns'][x]['unit'] or 'category'),'series':series_values,
                'xscale':spec.get('xscale','linear'),'yscale':spec.get('yscale','linear'),'xlim':spec.get('xlim'),'ylim':spec.get('ylim'),
                'comparison':tol,'aggregation':reduce,'error':error,'selected_rows':len(selected),'excluded_rows':excluded,'filter':spec.get('filter',{})})
            panels[-1]['legend']=spec.get('legend')
        except (FigureFailure,InvalidOperation) as exc:
            del table[table_start:]
            pending.append({'panel':spec.get('id'),'status':getattr(exc,'status','data_error'),'reason':str(exc),'details':getattr(exc,'details',{})})
    return panels,table,pending

def df_former(rows,overview,spec,out):
    """Reuse exact paired producer + independent verifier before regrouping by regime/size."""
    from ..adapters import paired_comparison as paired
    keys=spec.get('columns',{'instance':'instance_id','algorithm':'algorithm','seed':'seed','value':'makespan','assembly':'assembly_regime','size':'size_group'})
    if any(k not in overview['columns'] for k in keys.values()):raise FigureFailure('needs_definition','DF-Former column mapping is incomplete.')
    tol=tolerance(spec);clean=[];missing_rows=[];identities={};metadata={}
    for i,row in enumerate(rows,1):
        unit=str(row[keys['instance']]);group=(str(row[keys['assembly']]),str(row[keys['size']]))
        if unit in metadata and metadata[unit]!=group:raise FigureFailure('data_error','Instance belongs to conflicting groups.',instance=unit)
        metadata[unit]=group
        method=str(row[keys['algorithm']]);seed=str(row[keys['seed']])
        if method not in ['DF-Former',*BASELINES]:continue
        identity=(unit,method,seed)
        if identity in identities:raise FigureFailure('data_error','Duplicate instance/algorithm/seed.',identity=identity)
        identities[identity]=i
        if any(str(row[k]).strip().lower() in MISSING for k in (keys['value'],keys['seed'])):missing_rows.append(i);continue
        n=number(row[keys['value']])
        if n<0:raise FigureFailure('data_error','Negative makespan requires an explicit failed-run policy, not a winning observation.')
        if tol['number_type']=='integer' and n!=n.to_integral_value():raise FigureFailure('data_error','Integer makespan required.')
        clean.append(row)
    table=Path(out)/'df-input.csv';write_rows(table,clean,list(rows[0]))
    parameters={'unit_column':keys['instance'],'method_column':keys['algorithm'],'repeat_column':keys['seed'],'value_column':keys['value'],
        'candidate':'DF-Former','baselines':BASELINES,'direction':'lower','missing':'complete','candidate_repeats':1,'baseline_repeats':10}
    observation=paired.produce({'table':str(table)},parameters)
    verified=paired.verify({'table':str(table)},parameters,{'rule':'mean','min_win_rate':0},observation)
    if verified['status']=='insufficient_evidence' and observation['rows']:raise FigureFailure('statistics_failed','Independent paired verifier disagreed.')
    planned=spec.get('planned_instances')
    if planned is not None:
        if not isinstance(planned,list) or any(set(p)!={'instance_id','assembly_regime','size_group'} for p in planned):raise FigureFailure('needs_definition','planned_instances must declare instance_id, assembly_regime and size_group.')
        if len({p['instance_id'] for p in planned})!=len(planned):raise FigureFailure('data_error','Duplicate planned instance.')
        planned_meta={p['instance_id']:(p['assembly_regime'],p['size_group']) for p in planned}
        if any(u not in planned_meta or planned_meta[u]!=g for u,g in metadata.items()):raise FigureFailure('data_error','Observed instances disagree with preregistered registry.')
    else:planned_meta=metadata
    summary={};detail=[]
    for group in sorted(set(planned_meta.values())):
        for rule in ('mean','best'):
            summary[(group,rule)]={'assembly_regime':group[0],'size_group':group[1],'rule':rule,'win':0,'tie':0,'loss':0,
                'planned_total':sum(g==group for g in planned_meta.values()) if planned is not None else None,
                'observed_instances':sum(g==group for g in metadata.values()),'complete_instances':0,'denominator':0}
    for row in observation['rows']:
        candidate=Fraction(row['candidate']);item={'instance_id':row['unit'],'candidate':row['candidate'],'group':metadata[row['unit']],'repeat_counts':row['repeat_counts']}
        for rule in ('mean','best'):
            target=Fraction(row[rule]['reference']);delta=candidate-target
            eps=Fraction(str(tol['atol']))+Fraction(str(tol['rtol']))*abs(target)
            outcome='tie' if abs(delta)<=eps else 'win' if delta<0 else 'loss'
            item[rule]={**row[rule],'outcome':outcome};s=summary[(metadata[row['unit']],rule)];s[outcome]+=1;s['complete_instances']+=1;s['denominator']+=1
        detail.append(item)
    groups=paired.read_groups({'table':str(table)},parameters);missing=[]
    for unit in planned_meta:
        for method,expected in [('DF-Former',1),*[(b,10) for b in BASELINES]]:
            count=len(groups.get(unit,{}).get(method,{}))
            if count!=expected:missing.append({'instance_id':unit,'algorithm':method,'required':expected,'observed':count,'missing_repeats':max(0,expected-count),'excess_repeats':max(0,count-expected)})
    result={'formula_version':'df-min-of-per-baseline-means-v1','aggregation_order':['per_instance_per_algorithm_repeats','min_of_four_algorithm_summaries','compare_candidate_once','group_by_assembly_and_size'],
        'comparison':tol,'mean': [v for (g,r),v in summary.items() if r=='mean'],'best':[v for (g,r),v in summary.items() if r=='best'],
        'per_instance':detail,'missing_repeats':missing,'missing_value_rows':missing_rows,'planned_registry_provided':planned is not None,
        'independent_verifier_status':verified['status'],'missing_definitions':[] if planned is not None else ['planned_instances']}
    save(Path(out)/'df-statistics.json',result)
    write_rows(Path(out)/'df-mean.csv',result['mean']);write_rows(Path(out)/'df-best.csv',result['best'])
    return result

def write_rows(path,rows,fields=None):
    fields=fields or (list(rows[0]) if rows else [])
    with Path(path).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for row in rows:w.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in row.items()})
