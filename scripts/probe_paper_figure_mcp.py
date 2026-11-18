"""Actual MCP smoke probe with bounded child execution and retained diagnostics."""
import asyncio
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from reproproof.mcp_client import MCPHub,write_config
from reproproof.paper_figures.runner import load_request
from reproproof.paper_figures.contracts import save

if __name__=='__main__':
    out=ROOT/'runs/paper-mcp-probe';out.mkdir(exist_ok=True)
    req=load_request(ROOT/'examples/paper_figures/method-request.json');req['timeout_seconds']=25
    config={'version':1,'servers':{'paper':{'transport':'stdio','enabled':True,'command':'{python}','args':['-m','reproproof.mcp_figure_server','--out',str(out)],'cwd':'{root}',
        'env':{k:k for k in ('WINDIR','COMSPEC','TMP') if os.environ.get(k)},'allowed_tools':['render_paper_figure'],'auto_tools':['render_paper_figure'],'timeout_seconds':60}}}
    write_config(out/'mcp.json',config,ROOT)
    result=asyncio.run(MCPHub(out/'mcp.json',ROOT).call_tool('paper','render_paper_figure',{'request':req},automatic=True));save(out/'response.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
