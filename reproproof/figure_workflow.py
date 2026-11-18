"""Agent drawing route: bounded design -> real MCP -> editable artifacts -> report."""
import asyncio
import json
import os
from pathlib import Path
import re
import uuid
from .authoring_loop import save
from .scientific_diagrams import normalize,example

ROOT=Path(__file__).resolve().parents[1]

def figure_task(question,out,provider='offline',progress=None):
    dest=Path(out).resolve()/('figure-task-'+uuid.uuid4().hex);dest.mkdir(parents=True)
    events=[]
    def event(stage,status,**extra):
        item={'stage':stage,'status':status,**extra};events.append(item);save(dest/'figure-trace.json',events)
        if progress:progress(item)
    lower=question.casefold();scene=bool(re.search(r'卫星|satellite|星地|航天',lower));language='en' if re.search(r'英文|english',lower) else 'zh'
    from .drawing_templates import catalog,select_slide
    available=catalog();use_native=not scene and bool(available.get('slides')) and not re.search(r'自定义|custom|python|visio|重新绘制',lower)
    formats=['python']
    if re.search(r'visio|vsdx',lower):formats.append('visio')
    if re.search(r'ppt|powerpoint|可编辑|editable',lower) or len(formats)==1:formats.append('pptx')
    calls=[]
    if use_native:
        replacements=[]
        rename=re.search(r'(?:把|将)\s*[“"\']?([^“”"\'，。；]{1,60}?)[”"\']?\s*(?:改为|改成|替换为)\s*[“"\']?([^“”"\'，。；]{1,60})',question)
        if rename:replacements=[{'old':rename.group(1).strip(),'new':rename.group(2).strip()}]
        tool='use_drawing_template';arguments={'slide':select_slide(question),'replacements':replacements}
        event('select_template','completed',slide=arguments['slide'],template=available['id'])
        decision={'mode':'native_template_slide','reason':'使用用户提供的PPT原生页面，保留组、图形及参考来源。','template_sha256':available['sha256']}
    else:
        tool='render_scientific_figure';spec=example('satellite_scene' if scene else 'neural_network',language)
        if provider!='offline':
            from .planner import live_client
            from .authoring_loop import ValidatedLoop
            model,respond=live_client(provider,max_tokens=2600,thinking=False,timeout_seconds=65,audit_path=dest/'figure-model-calls.json')
            loop=ValidatedLoop(dest,{'task':'figure_design','question':question},respond,max_calls=2,event=lambda *args,**kw:None)
            prompt='Return JSON for the requested scientific illustration using the exact schema in the example. Only two kinds: neural_network or satellite_scene. Nodes must use existing kind tokens from the example or input/conv/attention/normalization/activation/pool/dense/output/add for neural networks; satellite/ground_station/terminal/cloud for scenes. Network nodes in forward topological order, at most 8 nodes; scene at most 3 satellites and 4 ground entities. Labels <=38 characters, detail <=65, title<=90. Edges only source,target,label,style(solid/dashed). Do not invent channel dimensions, physical orbit parameters, measured performance or experimental results. If unspecified, state explicit illustrative assumptions. No coordinates, code, paths, external images or scripts. Default language follows example.'
            def validate_plan(value):
                value=normalize(value)
                numbers=set(re.findall(r'\d+(?:\.\d+)?',question))
                details=' '.join(n['detail'] for n in value['nodes'])
                if set(re.findall(r'\d+(?:\.\d+)?',details))-numbers:raise ValueError('Do not add numerical dimensions or physical parameters absent from the user request.')
                if value['kind']!=spec['kind']:raise ValueError('Keep the requested figure category.')
                return value
            spec=loop.run('figure-spec',[{'role':'system','content':prompt},{'role':'user','content':json.dumps({'request':question,'example':spec},ensure_ascii=False)}],validate_plan)
            loop.complete();calls=list(respond.calls)
        save(dest/'figure-spec.json',spec);arguments={'spec':spec,'formats':formats}
        decision={'mode':'declarative_illustration','reason':'使用本地受控Python绘制预览，并按要求调用原生Office生成可编辑对象。','formats':formats}
    save(dest/'figure-plan.json',decision);event('mcp_call','running',tool=tool)
    from .mcp_client import MCPHub,write_config
    config={'version':1,'servers':{'scientific-figures':{'transport':'stdio','enabled':True,'command':'{python}',
        'args':['-m','reproproof.mcp_figure_server','--out',str(dest/'artifacts')],'cwd':'{root}',
        'env':{k:k for k in ('WINDIR','COMSPEC','TMP') if os.environ.get(k)},
        'allowed_tools':[tool],'auto_tools':[tool],'timeout_seconds':120}}}
    write_config(dest/'figure-mcp.json',config,ROOT);hub=MCPHub(dest/'figure-mcp.json',ROOT)
    response=asyncio.run(hub.call_tool('scientific-figures',tool,arguments,automatic=True));save(dest/'mcp-results.json',response)
    if response.get('isError'):raise ValueError('MCP figure tool failed; see saved response.')
    result=response.get('structuredContent')
    if not result:
        result=next((json.loads(c['text']) for c in response.get('content',[]) if c.get('type')=='text'),None)
    if not isinstance(result,dict) or 'status' not in result:raise ValueError('MCP figure tool returned no structured result.')
    for path in result.get('artifacts',{}).values():
        if not Path(path).resolve().is_relative_to(dest) or not Path(path).is_file():raise ValueError('MCP artifact is absent or outside the task directory.')
    event('mcp_call',result['status'],protocol=response.get('protocol_version'))
    good=result['status']=='created';status='completed' if good else 'partial' if result.get('artifacts') else 'blocked'
    answer=('已直接复制绘图模板第 '+str(arguments['slide'])+' 页并导出可编辑PPT及预览。' if use_native else '已通过 MCP 调用绘图工具，生成科学示意图及所请求的可编辑文件。') if good else '部分绘图导出尚未完成，请查看各后端状态与已生成文件。'
    if good and use_native and result.get('replacements'):answer+=' 已替换 '+str(sum(x['matched_fields'] for x in result['replacements']))+' 个原生文字字段。'
    answer+=' 本图是结构/场景示意，不是实验结果或性能验证。'+('示例参数沿用原模板；原模板未修改。' if use_native else '未指定的模型维度和物理参数没有作为测量值填入。')
    final={'status':status,'study_dir':str(dest),'report':str(dest/'figure-report.md'),'answer':answer,'stop_reason':answer,
           'provider':provider,'model_calls':calls,'scientific_status':'illustration_only','artifacts':result.get('artifacts',{}),
           'tool_result':result,'mcp_protocol':response.get('protocol_version'),'decision':decision}
    save(dest/'figure-result.json',final)
    (dest/'figure-report.md').write_text('# 科研绘图记录\n\n'+answer+'\n\n'+ '\n'.join('- ['+k+']('+Path(v).relative_to(dest).as_posix()+')' for k,v in final['artifacts'].items())+'\n\n## 使用范围\n\n'+'\n'.join('- '+v for v in result.get('assumptions',[])),encoding='utf-8')
    return final
