"""Editable scientific illustrations from bounded declarative specifications.

Model text is data only: no eval, generated Python, macros or arbitrary assets.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import textwrap
import uuid
import zipfile

ROOT=Path(__file__).resolve().parents[1]
W,H=13.333,7.5
INK='#20354B';TEAL='#167D8D';BLUE='#376CB3';PALE='#ECF5FA';GRAY='#65758B';GOLD='#B57920'
KINDS={'input','conv','attention','normalization','activation','pool','dense','output','add','satellite','ground_station','terminal','cloud'}

def _text(value,limit=120):
    if not isinstance(value,str) or not value.strip() or len(value)>limit or any(ord(c)<32 and c!='\n' for c in value):raise ValueError('Invalid bounded diagram text')
    return value.strip()

def normalize(spec):
    if not isinstance(spec,dict) or set(spec)-{'kind','title','subtitle','nodes','edges','language','assumptions'}:raise ValueError('Unknown scientific figure fields')
    if not isinstance(spec.get('kind'),str) or spec['kind'] not in {'neural_network','satellite_scene'}:raise ValueError('Choose neural_network or satellite_scene')
    nodes=spec.get('nodes');edges=spec.get('edges',[])
    if not isinstance(nodes,list) or not 2<=len(nodes)<=10 or not isinstance(edges,list) or len(edges)>18:raise ValueError('Figure budget: 2-10 nodes, at most 18 edges')
    ids=set();clean=[]
    for node in nodes:
        if not isinstance(node,dict) or set(node)-{'id','kind','label','detail'}:raise ValueError('Invalid node schema')
        name=node.get('id')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,35}',name) or name in ids:raise ValueError('Node IDs must be unique safe identifiers')
        kind=node.get('kind')
        allowed=KINDS-{'satellite','ground_station','terminal','cloud'} if spec['kind']=='neural_network' else {'satellite','ground_station','terminal','cloud'}
        if not isinstance(kind,str) or kind not in allowed:raise ValueError('Unsupported node kind for this figure')
        ids.add(name);clean.append({'id':name,'kind':kind,'label':_text(node.get('label'),38),'detail':_text(node['detail'],65) if node.get('detail') else ''})
    connections=[];seen=set()
    for edge in edges:
        if not isinstance(edge,dict) or set(edge)-{'source','target','label','style'}:raise ValueError('Invalid edge schema')
        source,target=edge.get('source'),edge.get('target')
        if not isinstance(source,str) or not isinstance(target,str) or source not in ids or target not in ids or source==target or (source,target) in seen:raise ValueError('Invalid or duplicated edge endpoints')
        seen.add((source,target));style=edge.get('style','solid')
        if style not in {'solid','dashed'}:raise ValueError('Invalid line style')
        connections.append({'source':source,'target':target,'label':_text(edge['label'],35) if edge.get('label') else '', 'style':style})
    if spec['kind']=='neural_network':
        order={n['id']:i for i,n in enumerate(clean)}
        if len(clean)>8:raise ValueError('This layout supports at most 8 network stages; split a larger network into figures.')
        if any(order[e['source']]>=order[e['target']] for e in connections):raise ValueError('Network nodes must be in forward topological order; recurrent networks need a dedicated layout.')
    else:
        space=[n for n in clean if n['kind']=='satellite'];ground=[n for n in clean if n['kind']!='satellite']
        if not 1<=len(space)<=3 or not 1<=len(ground)<=4:raise ValueError('Scene supports 1-3 satellites and 1-4 ground entities.')
    language=spec.get('language','en')
    if language not in {'en','zh'}:raise ValueError('Language must be en or zh')
    assumptions=spec.get('assumptions',[])
    if not isinstance(assumptions,list) or len(assumptions)>8:raise ValueError('At most 8 assumptions')
    return {'kind':spec['kind'],'title':_text(spec.get('title'),90),'subtitle':_text(spec['subtitle'],150) if spec.get('subtitle') else '',
            'language':language,'nodes':clean,'edges':connections,'assumptions':[_text(x,250) for x in assumptions]}

def example(kind,language='en'):
    zh=language=='zh'
    if kind=='neural_network':
        labels=['输入','卷积起始层','卷积模块 A','卷积模块 B','相加','全局池化','分类器'] if zh else ['Input','Conv stem','Conv block A','Conv block B','Add','Global pool','Classifier']
        kinds=['input','conv','conv','conv','add','pool','output'];ids=['input','stem','block_a','block_b','add','pool','head']
        return normalize({'kind':kind,'language':language,'title':'残差卷积网络结构示意' if zh else 'Residual convolutional network',
            'subtitle':'可编辑结构示例；未指定的通道数、核大小和张量维度不作推定。' if zh else 'Editable architecture example · channels, kernels and tensor dimensions are unspecified',
            'nodes':[{'id':i,'kind':k,'label':l,'detail':('特征提取' if zh else 'Feature extraction') if k=='conv' else ''} for i,k,l in zip(ids,kinds,labels)],
            'edges':[{'source':a,'target':b} for a,b in zip(ids,ids[1:])]+[{'source':'stem','target':'add','label':'跳跃连接' if zh else 'Skip connection','style':'dashed'}],
            'assumptions':['Illustrative CNN topology, not a reconstruction of a particular paper or trained model.']})
    ids=['sat_a','sat_b','gateway','terminal','network'];kinds=['satellite','satellite','ground_station','terminal','cloud']
    labels=['卫星 A','卫星 B','地面站','用户终端','地面网络'] if zh else ['Satellite A','Satellite B','Ground gateway','User terminal','Terrestrial network']
    return normalize({'kind':'satellite_scene','language':language,'title':'卫星与地面协同通信场景' if zh else 'Satellite and ground communication scenario',
        'subtitle':'概念示意，非比例绘制；不代表轨道仿真或链路性能计算。' if zh else 'Conceptual illustration · not to scale · no orbital or link-budget simulation',
        'nodes':[{'id':i,'kind':k,'label':l} for i,k,l in zip(ids,kinds,labels)],
        'edges':[{'source':'sat_a','target':'sat_b','label':'星间链路' if zh else 'Inter-satellite link','style':'dashed'},
                 {'source':'gateway','target':'sat_a','label':'馈电链路' if zh else 'Feeder link'},
                 {'source':'sat_b','target':'terminal','label':'业务链路' if zh else 'Service link'},
                 {'source':'gateway','target':'network','label':'地面回传' if zh else 'Ground backhaul','style':'dashed'}],
        'assumptions':['Illustrative connectivity only; orbit altitude, beam footprint, latency and capacity are not inferred.']})

def layout(spec):
    s=normalize(spec);items=[];positions={};zh=s['language']=='zh'
    def shape(kind,x,y,w,h,fill='none',stroke=INK,**kw):
        items.append({'type':kind,'x':x,'y':y,'w':w,'h':h,'fill':fill,'stroke':stroke,**kw})
    def text(value,x,y,w,h=.35,size=16,color=INK,bold=False,align='center'):
        if value:
            char_width=1.0 if re.search(r'[\u3400-\u9fff]',value) else .56
            columns=max(3,int(w*72/(size*char_width)))
            lines=[line for raw in value.split('\n') for line in (textwrap.wrap(raw,width=columns) or [''])]
            size=min(size,h*72/(max(1,len(lines))*1.22))
            shape('text',x,y,w,h,text='\n'.join(lines),size=size,color=color,bold=bold,align=align)
    def line(points,color=TEAL,width=1.6,dashed=False,arrow=False):items.append({'type':'line','points':points,'stroke':color,'width':width,'dashed':dashed,'arrow':arrow})
    text(s['title'],.55,.3,12.2,.55,27,bold=True,align='left');text(s['subtitle'],.55,.93,12.2,.45,12,GRAY,align='left')
    line([[.55,1.48],[12.78,1.48]],'#D5E2EB',.8)
    if s['kind']=='neural_network':
        n=len(s['nodes']);step=11.4/(n-1);width=min(1.4,step*.76)
        shape('rect',.48,2.55,12.36,2.5,'#F7FAFC','none')
        for i,node in enumerate(s['nodes']):positions[node['id']]={'x':.95+i*step,'y':3.78,'w':.48 if node['kind']=='add' else width,'h':.48 if node['kind']=='add' else 1.15}
        skip=0
        for edge in s['edges']:
            a,b=positions[edge['source']],positions[edge['target']];x1=a['x']+a['w']/2;x2=b['x']-b['w']/2
            if x2-x1>step*1.1:
                y=2.15-skip*.35;skip+=1
                if y<1.72:raise ValueError('Too many skip paths for a clear single-row layout.')
                line([[a['x'],a['y']-a['h']/2],[a['x'],y],[b['x'],y],[b['x'],b['y']-b['h']/2]],GOLD,dashed=True,arrow=True)
                text(edge['label'],a['x'],y-.35,b['x']-a['x'],.3,13,GOLD)
            else:
                line([[x1,a['y']],[x2,b['y']]],arrow=True)
                if edge['label']:text(edge['label'],x1,4.45,max(.65,x2-x1),.3,11,GRAY)
        for i,node in enumerate(s['nodes']):
            p=positions[node['id']];x,y,w,h=p['x'],p['y'],p['w'],p['h']
            if node['kind']=='add':shape('ellipse',x-w/2,y-h/2,w,h,'#FFF3DA',GOLD);text('+',x-w/2,y-h/2,w,h,24,GOLD)
            else:
                if node['kind'] in {'input','conv'}:
                    shape('rect',x-w/2+.10,y-h/2-.16,w,h,'#DDEAF5','#89A6C4')
                    shape('rect',x-w/2+.05,y-h/2-.08,w,h,'#E7F0F8','#89A6C4')
                fill='#E2F1EF' if node['kind'] in {'pool','output','dense'} else '#EDF4FB'
                shape('rect',x-w/2,y-h/2,w,h,fill,TEAL if node['kind'] in {'pool','output','dense'} else BLUE)
                text(node['label'],x-w/2+.06,y-.40,w-.12,.8,16,bold=True)
            text(node['detail'],x-.85,4.65,1.7,.6,11,GRAY)
            text(f'{i+1:02d}',x-.3,5.4,.6,.32,12,GRAY)
        text('箭头表示数据流；虚线表示跳跃连接。' if zh else 'Arrows indicate data flow; dashed paths indicate skip connections.',.7,6.3,12,.45,13,GRAY)
    else:
        shape('rect',.48,1.75,12.36,2.15,'#F1F7FD','none');shape('rect',.48,4.3,12.36,2.55,'#F3F7F1','none')
        text('空间段' if zh else 'SPACE SEGMENT',.7,1.82,2.6,.25,11,BLUE,bold=True,align='left')
        text('地面段' if zh else 'GROUND SEGMENT',.7,4.38,2.6,.25,11,TEAL,bold=True,align='left')
        space=[v for v in s['nodes'] if v['kind']=='satellite'];ground=[v for v in s['nodes'] if v['kind']!='satellite']
        for nodes,y in [(space,2.8),(ground,5.55)]:
            for i,node in enumerate(nodes):
                x=6.66 if len(nodes)==1 else (3.5+i*6.3/(len(nodes)-1) if y<4 else 2.3+i*8.7/(len(nodes)-1))
                positions[node['id']]={'x':x,'y':y,'w':1.55,'h':.7}
        for edge in s['edges']:
            a,b=positions[edge['source']],positions[edge['target']];same=abs(a['y']-b['y'])<.1
            if same:
                d=1 if b['x']>a['x'] else -1
                y=a['y'] if a['y']<4 else 6.85
                points=[[a['x']+d*.85,a['y']],[a['x']+d*.95,y],[b['x']-d*.95,y],[b['x']-d*.85,b['y']]]
                if y>4:points=[[a['x']-.5,a['y']],[a['x']-1.5,a['y']],[a['x']-1.5,y],[b['x']+1.5,y],[b['x']+1.5,b['y']],[b['x']+.7,b['y']]]
                line(points,GOLD if y<4 else TEAL,dashed=edge['style']=='dashed',arrow=True)
                text(edge['label'],min(a['x'],b['x'])+.8,y-.42 if y<4 else y-.35,abs(b['x']-a['x'])-1.6 if y<4 else 2.5,.32,12,GRAY)
            else:
                up=a['y']>b['y'];sy=a['y']-.45 if up else a['y']+.45;ty=b['y']+.45 if up else b['y']-.45
                line([[a['x'],sy],[b['x'],ty]],BLUE,arrow=True,dashed=edge['style']=='dashed')
                mid=(a['x']+b['x'])/2;text(edge['label'],mid+.15,3.89,2,.32,12,BLUE,align='left')
        for node in s['nodes']:
            p=positions[node['id']];x,y=p['x'],p['y'];kind=node['kind']
            if kind=='satellite':
                for direction in (-1,1):
                    shape('rect',x+direction*.55-.42,y-.25,.84,.5,'#A9C7E9',BLUE)
                    for off in (.2,.4,.6):line([[x+direction*.55-.42+off,y-.25],[x+direction*.55-.42+off,y+.25]],'#F6FAFE',.6)
                shape('rect',x-.23,y-.32,.46,.64,'#E8D8B8',GOLD)
                line([[x,y+.32],[x+.19,y+.54]],GOLD,1.2);shape('ellipse',x+.07,y+.43,.26,.16,'#FFF6E3',GOLD)
            elif kind=='ground_station':
                shape('ellipse',x-.36,y-.35,.72,.28,'#DCEAE5',TEAL)
                line([[x,y-.1],[x,y+.3]],TEAL,2);line([[x-.35,y+.32],[x+.35,y+.32]],TEAL,2)
                line([[x,y-.22],[x+.35,y-.55]],TEAL,1.2);shape('ellipse',x+.28,y-.62,.12,.12,TEAL,TEAL)
            elif kind=='terminal':
                shape('rect',x-.38,y-.25,.76,.48,'#E8EEF4',INK);line([[x-.48,y+.31],[x+.48,y+.31]],INK,2)
            else:
                for dx,dy,ww,hh in [(-.55,-.18,.6,.43),(-.26,-.4,.62,.65),(.09,-.22,.66,.45)]:shape('ellipse',x+dx,y+dy,ww,hh,'#E2EBF4',BLUE)
                shape('rect',x-.38,y+.04,.83,.22,'#E2EBF4','none')
            text(node['label'],x-1.25,y-.72 if kind=='satellite' else y+.63,2.5,.4,16,bold=True)
            if node['detail']:text(node['detail'],x-1.3,y+1.02,2.6,.3,11,GRAY)
        text('链路为概念连接；不推定轨道或性能参数。' if zh else 'Links describe conceptual connectivity, not simulated trajectories or measured performance.',.7,7.03,12,.24,11,GRAY)
    return {'width':W,'height':H,'items':items,'positions':positions,'scientific_status':'illustration_only'}

def render_python(scene,out):
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.patches import Rectangle,Ellipse,FancyArrowPatch
    from matplotlib import rc_context,font_manager
    out=Path(out);figure=Figure(figsize=(W,H),dpi=180);FigureCanvasAgg(figure);ax=figure.add_axes([0,0,1,1]);ax.set(xlim=(0,W),ylim=(H,0));ax.axis('off')
    with rc_context({'pdf.fonttype':42,'svg.fonttype':'none','text.usetex':False}):
        for p in scene['items']:
            kind=p['type']
            if kind in {'rect','ellipse'}:
                cls=Rectangle if kind=='rect' else Ellipse
                args=((p['x'],p['y']),p['w'],p['h']) if kind=='rect' else ((p['x']+p['w']/2,p['y']+p['h']/2),p['w'],p['h'])
                ax.add_patch(cls(*args,facecolor=p['fill'],edgecolor=p['stroke'],linewidth=1.1))
            elif kind=='text':
                # Explicit bilingual font family; Matplotlib embeds actual glyphs in PDF.
                ax.text(p['x'] if p['align']=='left' else p['x']+p['w']/2,p['y']+p['h']/2,p['text'],ha=p['align'],va='center',
                    fontsize=p['size'],color=p['color'],weight='bold' if p['bold'] else 'normal',fontfamily=['Arial','Microsoft YaHei'],linespacing=1.2,parse_math=False)
            else:
                points=p['points']
                for i,(a,b) in enumerate(zip(points,points[1:])):
                    if p['arrow'] and i==len(points)-2:
                        ax.add_patch(FancyArrowPatch(a,b,arrowstyle='-|>',mutation_scale=13,linewidth=p['width'],color=p['stroke'],linestyle='--' if p['dashed'] else '-',shrinkA=0,shrinkB=0))
                    else:ax.plot([a[0],b[0]],[a[1],b[1]],color=p['stroke'],linewidth=p['width'],linestyle='--' if p['dashed'] else '-')
        figure.canvas.draw();renderer=figure.canvas.get_renderer();issues=[]
        for text in ax.texts:
            box=text.get_window_extent(renderer)
            if box.x0<0 or box.y0<0 or box.x1>figure.bbox.width or box.y1>figure.bbox.height:issues.append('Text outside canvas: '+text.get_text())
            if text.get_fontsize()<9:issues.append('Label requires larger box or shorter text: '+text.get_text())
        for ext in ('png','svg','pdf'):figure.savefig(out/f'figure.{ext}',dpi=180,facecolor='white')
    return {'canvas_bounds_passed':not issues,'issues':issues,'visual_review_required':True}

def create_scientific_figure(spec,out,formats=('python','pptx'),*,inprocess_office=False):
    from .authoring_loop import save
    from .formatting_agent import _environment
    from .authoring_runtime import runtime_paths
    if not isinstance(formats,(list,tuple)) or not formats or set(formats)-{'python','pptx','visio'}:raise ValueError('Formats must select python, pptx or visio')
    normalized=normalize(spec);dest=Path(out).resolve()/('illustration-'+uuid.uuid4().hex);dest.mkdir(parents=True)
    scene=layout(normalized);save(dest/'figure-spec.json',normalized);save(dest/'figure-scene.json',scene)
    checks=render_python(scene,dest);artifacts={ext:str(dest/f'figure.{ext}') for ext in ('png','svg','pdf')};backends={'python':{'status':'created','engine':'matplotlib'}}
    for backend in ('pptx','visio'):
        if backend not in formats:continue
        command=[sys.executable,'-m','reproproof.scene_office_worker','--input',str(dest/'figure-scene.json'),'--out',str(dest),'--backend',backend]
        try:
            if inprocess_office:
                from .scene_office_worker import main
                main(command[3:])
            else:
                p=subprocess.run(command,cwd=ROOT,env=_environment(),capture_output=True,timeout=75,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                (dest/f'{backend}.stdout.log').write_bytes(p.stdout);(dest/f'{backend}.stderr.log').write_bytes(p.stderr)
            result=json.loads((dest/f'{backend}-result.json').read_text(encoding='utf-8'))
            backends[backend]=result
            if result['status']=='created':artifacts.update(result['artifacts'])
        except (OSError,ValueError,ImportError,subprocess.TimeoutExpired) as exc:backends[backend]={'status':'blocked','reason':type(exc).__name__+'; inspect runtime and Office availability'}
    save(dest/'figure-checks.json',checks)
    result={'status':'created' if all(v['status']=='created' for v in backends.values()) and checks['canvas_bounds_passed'] else 'partial',
        'study_dir':str(dest),'artifacts':artifacts,'backends':backends,'checks':checks,'scientific_status':'illustration_only',
        'spec_sha256':hashlib.sha256((dest/'figure-spec.json').read_bytes()).hexdigest(),'assumptions':normalized['assumptions']}
    save(dest/'figure-result.json',result)
    (dest/'reproduce_figure.py').write_text('''"""Run from the ReproProof project environment; edit figure-spec.json to change the illustration."""
import json
from pathlib import Path
from reproproof.scientific_diagrams import create_scientific_figure
if __name__ == '__main__':
    here=Path(__file__).resolve().parent
    print(create_scientific_figure(json.loads((here/'figure-spec.json').read_text(encoding='utf-8')),here/'reproduced',formats=('python',)))
''',encoding='utf-8')
    (dest/'REPRODUCE.txt').write_text('Run in the ReproProof Python environment:\npython -m reproproof.scientific_diagrams --spec figure-spec.json --out reproduced --formats python\nThe renderer is reviewed project code, not arbitrary Python generated by a model.\n',encoding='utf-8')
    with zipfile.ZipFile(dest/'figure-source.zip','w',zipfile.ZIP_DEFLATED) as z:
        for name in ('figure-spec.json','figure-scene.json','reproduce_figure.py','REPRODUCE.txt','figure.svg'):z.write(dest/name,name)
    artifacts.update(spec=str(dest/'figure-spec.json'),bundle=str(dest/'figure-source.zip'))
    save(dest/'figure-result.json',result)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--spec',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--formats',nargs='+',default=['python','pptx'])
    a=p.parse_args();print(json.dumps(create_scientific_figure(json.loads(a.spec.read_text(encoding='utf-8')),a.out,a.formats),ensure_ascii=False))
