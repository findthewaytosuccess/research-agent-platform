"""Real Agent and MCP end-to-end demos, plus clearly labelled DF fixtures."""
import argparse
import asyncio
import copy
import json
import os
from pathlib import Path
import sys
import time
import uuid

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.paper_figures.runner import run_figure,load_request
from reproproof.paper_figures.contracts import save,digest

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,default=ROOT/'runs/paper-figures-final');p.add_argument('--no-template',action='store_true');p.add_argument('--resources',type=Path,default=ROOT.parent/'research_plotting_resources_20261118');a=p.parse_args()
    out=a.out.resolve()/('acceptance-'+uuid.uuid4().hex[:12]);out.mkdir(parents=True);started=time.monotonic()
    from reproproof.reproduction_runner import run_recipe,replay_recipe
    evidence=run_recipe('adam_counterexample',out/'experiments');bundle=Path(evidence['run_dir']);replay=replay_recipe(bundle);save(out/'independent-experiment-replay.json',replay)
    req={'kind':'statistical','data_path':str(bundle/'raw/trajectories.csv'),'experiment_bundle':str(bundle),'data_kind':'executed_synthetic_experiment',
        'units':{'t':'step','cumulative_regret':'dimensionless','x_after':'dimensionless'},
        'panels':[{'id':pid,'kind':'line','x':'t','y':metric,'series':'method','number_type':'float','tolerance':{'atol':1e-10,'rtol':1e-10},'title':title} for pid,metric,title in [('regret','cumulative_regret','Finite-horizon cumulative regret'),('trajectory','x_after','Projected iterate')]],
        'style':{'font_family':'Times New Roman','font_size':8,'height_inches':3.3,'legend':'below','wspace':.1,'hspace':.2},
        'caption':{'aggregation':'none','text':'Finite trajectories from an executed one-dimensional periodic-gradient counterexample (C=3, alpha=0.5, 3000 steps). Each method has one deterministic trajectory. No seed uncertainty is estimated. This is not a MNIST/CIFAR experiment or an asymptotic convergence claim.'},
        'body_reference':'The independently replayed trajectory data compare the four registered methods only under the frozen one-dimensional protocol.'}
    if not a.no_template:req['template']={'id':'ieee-transactions','width':'text','required':True}
    save(out/'statistical-request.json',req)
    from reproproof.agent import run_agent
    agent=run_agent('使用真实实验数据绘图并核验，按给定指标规格生成论文图。',out,provider='offline',network=False,embedding='lexical',intent_provider='offline',plot_request=req);save(out/'agent-result.json',agent)
    statistical=agent.get('figure',{});save(out/'statistical-result.json',statistical)
    # Fresh deterministic MCP tool; no upstream enhanced-image directory is read.
    from reproproof.mcp_client import MCPHub,write_config
    method=load_request(ROOT/'examples/paper_figures/method-request.json');method['style']['height_inches']=3.4
    config={'version':1,'servers':{'paper-figures':{'transport':'stdio','enabled':True,'command':'{python}','args':['-m','reproproof.mcp_figure_server','--out',str(out/'mcp-output')],'cwd':'{root}',
        'env':{k:k for k in ('WINDIR','COMSPEC','TMP') if os.environ.get(k)},'allowed_tools':['render_paper_figure'],'auto_tools':['render_paper_figure'],'timeout_seconds':120}}}
    write_config(out/'mcp.json',config,ROOT);hub=MCPHub(out/'mcp.json',ROOT)
    try:response=asyncio.run(hub.call_tool('paper-figures','render_paper_figure',{'request':method},automatic=True))
    except Exception as exc:response={'isError':True,'structuredContent':{'status':'failed','reason':str(exc)}}
    save(out/'mcp-response.json',response)
    method_result=response.get('structuredContent') or next((json.loads(c['text']) for c in response.get('content',[]) if c['type']=='text'),{})
    save(out/'method-result.json',method_result)
    method_paper=None
    if not a.no_template:
        method['template']={'id':'elsevier-elsarticle','width':'text','required':True};method_paper=run_figure(method,out/'method-paper');save(out/'method-paper-result.json',method_paper)
    # A failure trajectory through the same public figure runner.
    missing=run_figure({'kind':'statistical','data_path':str(out/'not-provided.csv')},out/'negative');save(out/'missing-data-result.json',missing)
    empty_req=copy.deepcopy(req);empty_req.pop('template',None);empty_req['custom_program']=''
    empty=run_figure(empty_req,out/'negative');save(out/'empty-plot-result.json',empty)
    df_req=load_request(ROOT/'examples/paper_figures/df-request.json');df=run_figure(df_req,out/'df-fixture');save(out/'df-fixture-result.json',df)
    df_best=run_figure({**df_req,'df_rule':'best'},out/'df-fixture');save(out/'df-best-fixture-result.json',df_best)
    # Reference only supplies palette/layout; the actual trajectories stay fixed.
    reference=a.resources/'sources/CoDA/assets/line-18.png';styled=None
    if reference.exists():
        style_req=copy.deepcopy(req);style_req.pop('template',None);style_req['reference_image']=str(reference);style_req['style'].pop('height_inches',None)
        styled=run_figure(style_req,out/'reference-style');save(out/'reference-style-result.json',styled)
    local_edit=None
    if statistical.get('status')=='completed':
        local_edit=run_figure(None,Path(statistical['study_dir']).parent,resume=statistical['study_dir'],patch={'panel_id':'regret','legend':'upper left'});save(out/'local-edit-result.json',local_edit)
    from reproproof.vision_review import vision_configuration
    edit_preserved=bool(local_edit and local_edit.get('status')=='completed' and digest(local_edit['artifacts']['data'])==digest(statistical['artifacts']['data']))
    report={'local_edit_data_unchanged':edit_preserved,'data_kind':'executed_synthetic_experiment + explicitly labelled DF interface fixture','experiment_status':evidence['status'],'independent_replay':replay.get('verification_recomputed'),
        'agent_graph':agent.get('graph'),'provider':'offline','model_calls':0,'api_cost_usd':0,'image_generation_calls':0,'elapsed_seconds':round(time.monotonic()-started,3),
        'statistical':statistical,'method_mcp':method_result,'method_paper':method_paper,'missing_data':missing,'empty_plot':empty,'df_fixture':df,'df_best_fixture':df_best,
        'reference_style':styled,'local_edit':local_edit,'vision_configuration':vision_configuration(),
        'real_df_former_validation':'pending: no user DF-Former + four 10-repeat baseline data supplied',
        'passed':statistical.get('status')=='completed' and method_result.get('status')=='completed' and missing['status']=='needs_data' and empty['status']=='validation_failed' and df['status']=='completed' and df_best['status']=='completed' and edit_preserved and (styled is None or styled['status']=='completed') and (a.no_template or method_paper['status']=='completed')}
    save(out/'acceptance.json',report)
    (out/'README.md').write_text('# 本机论文绘图验收\n\n本目录包含实际执行的数值实验、Agent 绘图、MCP 方法图及失败轨迹。DF 数据仅为明确标注的测试夹具。\n\n'+
        '\n'.join('- ['+name+']('+Path(r['report']).relative_to(out).as_posix()+') — '+r['status'] for name,r in [('统计图',statistical),('方法图 MCP',method_result),('缺数据',missing),('空绘图程序',empty),('DF 均值口径测试',df),('DF 最好值口径测试',df_best)] if r.get('report'))+
        '\n\n[完整验收记录](acceptance.json) · [实验独立重放](independent-experiment-replay.json)\n',encoding='utf-8')
    print(json.dumps({'passed':report['passed'],'directory':str(out),'report':str(out/'README.md'),'acceptance':str(out/'acceptance.json')},ensure_ascii=False,indent=2));return 0 if report['passed'] else 1

if __name__=='__main__':raise SystemExit(main())
