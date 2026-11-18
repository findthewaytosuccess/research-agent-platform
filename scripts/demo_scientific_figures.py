"""Actual Agent + MCP + native Office acceptance for architecture and satellite figures."""
import argparse
import json
from pathlib import Path
import sys
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.agent import run_agent

def main():
    p=argparse.ArgumentParser();p.add_argument('--provider',choices=['offline','deepseek','local'],default='offline');a=p.parse_args()
    out=ROOT/'runs'/('scientific-figures-'+uuid.uuid4().hex[:10]);out.mkdir()
    queries=[('network','请直接使用我提供的PPT绘图模板第23页，生成残差神经网络结构图和可编辑PPT。'),
        ('satellite','请绘制卫星通信场景示意图，输出PPT和Visio、Python预览；包含两颗卫星、地面站、用户终端及地面网络，标注星间链路和上下行连接，未指定轨道高度。')]
    results=[];print('Output: '+str(out),flush=True)
    for name,q in queries:
        r=run_agent(q,out,provider=a.provider,network=False,embedding='lexical',intent_provider='offline',progress=lambda e:print(name+' '+e['node']+' '+e['status'],flush=True))
        results.append({'name':name,**r})
    passed=all(r['status']=='completed' and r.get('figure',{}).get('mcp_protocol') for r in results)
    (out/'acceptance.json').write_text(json.dumps({'passed':bool(passed),'results':results},ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':bool(passed),'report':str(out/'acceptance.json')},ensure_ascii=False),flush=True)
    return 0 if passed else 1

if __name__=='__main__':raise SystemExit(main())
