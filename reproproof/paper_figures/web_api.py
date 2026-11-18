"""Adapters to the existing loopback HTTP server, executor and chat history."""
import copy
import json
from pathlib import Path
import threading
import time
import uuid
from .contracts import enforce_policy,FigureFailure
from .runner import ROOT,load_request


def scoped_request(server,request,chat_id,upload_ids=()):
    request=copy.deepcopy(request)
    enforce_policy(request)
    uploads=server.uploads.resolve(chat_id,list(upload_ids)) if upload_ids else []
    field='method_path' if request.get('kind')=='method' else 'data_path'
    suffixes={'.md','.txt'} if field=='method_path' else {'.csv','.json'}
    inputs=[p for p in uploads if p.suffix.lower() in suffixes]
    if not request.get(field) and len(inputs)==1:request[field]=str(inputs[0])
    images=[p for p in uploads if p.suffix.lower() in {'.png','.jpg','.jpeg'}]
    if not request.get('reference_image') and len(images)==1:request['reference_image']=str(images[0])
    for key in ('data_path','method_path','reference_image','experiment_bundle'):
        if not request.get(key):continue
        p=Path(request[key]);p=(p if p.is_absolute() else ROOT/p).resolve()
        if not p.is_relative_to(server.out) and not p.is_relative_to(ROOT/'examples'):raise ValueError('网页绘图只读取已上传附件、当前输出目录或项目公开样例。')
        if p.is_relative_to(server.out/'private-uploads') and p not in uploads:raise ValueError('请在本会话选择对应附件。')
        request[key]=str(p)
    if uploads:
        server.mark_private_chat(chat_id)
        request['allow_remote']=False
        if request.get('provider') not in (None,'offline','local'):raise ValueError('私有附件只能使用本地模型或离线提取。')
    return request


def post(handler,route,value):
    server=handler.server
    if route=='/api/figures/cancel':
        if set(value)!={'job_id'}:raise ValueError('需要本次绘图任务编号。')
        with server.lock:
            event=server.paper_cancel.get(value['job_id'])
            job=server.jobs.get(value['job_id'])
            if event is None or job is None:raise ValueError('找不到可取消的绘图任务。')
            if job['status'] in {'queued','running'}:event.set()
        return handler.send_content(200,{'status':'cancel_requested','job_id':value['job_id']})
    if set(value)-{'spec','chat_id','upload_ids','resume','patch'}:raise ValueError('绘图任务字段无效。')
    chat_id=value.get('chat_id')
    if chat_id and not server.chat_store.get(chat_id):raise ValueError('会话不存在。')
    chat_id=chat_id or server.chat_store.create('论文绘图')['id']
    resume=value.get('resume');spec=value.get('spec')
    if resume:
        p=Path(resume);p=(p if p.is_absolute() else server.out/p).resolve()
        if not p.is_relative_to(server.out/'figures') or not p.name.startswith('paper-figure-') or not (p/'web-owner.json').exists():raise ValueError('请选择本会话的绘图任务。')
        if json.loads((p/'web-owner.json').read_text(encoding='utf-8'))['chat_id']!=chat_id:raise ValueError('此任务不属于当前会话。')
        resume=str(p)
        # Resume already owns its frozen inputs. It may not redirect to other files.
        if spec is not None:raise ValueError('恢复时仅支持样式局部修改；数据修改请新建任务。')
        enforce_policy(json.loads((p/'request.json').read_text(encoding='utf-8')))
    else:
        if not isinstance(spec,dict):raise ValueError('需要绘图规格。')
        spec=scoped_request(server,spec,chat_id,value.get('upload_ids',[]))
    with server.lock:
        if sum(j['status'] in {'queued','running'} for j in server.jobs.values())>=8:return handler.send_content(429,{'error':'任务队列已满。'})
        if resume and any(j.get('figure_task')==resume and j['status'] in {'queued','running'} for j in server.jobs.values()):return handler.send_content(409,{'error':'此绘图任务正在运行。'})
        job_id=uuid.uuid4().hex
        server.chat_store.append(chat_id,'user','恢复并核验论文图' if resume else '根据所选数据与规格生成并核验论文图')
        message=server.chat_store.append(chat_id,'assistant','',job_id=job_id,status='pending')
        server.jobs[job_id]={'id':job_id,'chat_id':chat_id,'status':'queued','message':'等待绘图与核验…','started':time.monotonic(),'figure_task':resume}
        server.paper_cancel[job_id]=threading.Event()
    arguments={'paper_figure_job':True,'spec':spec,'resume':resume,'patch':value.get('patch'),'chat_id':chat_id,'assistant_message_id':message['id']}
    server.executor.submit(server.execute_job,job_id,arguments)
    return handler.send_content(202,{'id':job_id,'status':'queued','chat_id':chat_id})


def execute(server,job_id,args):
    from .runner import run_figure
    from .contracts import save
    def progress(event):
        with server.lock:server.jobs[job_id].update(message=event['stage']+' · '+event['status'],progress={**event,'node':'paper_figure'},figure_task=event['study_dir'])
        save(Path(event['study_dir'])/'web-owner.json',{'chat_id':args['chat_id']})
    result=run_figure(args['spec'],server.out/'figures',resume=args.get('resume'),patch=args.get('patch'),cancel_event=server.paper_cancel[job_id],progress=progress)
    result['answer']='论文图状态：'+result['status']+'。\n\n'+result.get('reason','')+'\n\n请打开数值检查、图注和导出文件。'
    return result


def artifacts_for(result):
    """Only this invocation's candidate; old failed/enhanced files never win."""
    task=Path(result['study_dir']);files=[p for p in task.iterdir() if p.is_file()]
    folders={Path(v).parent for v in result.get('artifacts',{}).values() if isinstance(v,str)}
    for folder in folders:files.extend(p for p in folder.iterdir() if p.is_file())
    if result['status']!='completed':files=[p for p in files if p.name not in {'figure.pdf','figure.png','figure.svg','figure.drawio','paper.pdf','figure-source.zip'}]
    return sorted(set(files))
