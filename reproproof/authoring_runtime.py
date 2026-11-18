"""Discover configured artifact runtimes without touching credentials."""
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import re

def _current_path(value):
    if not value:return value
    p=Path(value)
    if p.exists():return str(p)
    parts=p.parts
    # Repair only known versioned runtime paths, never search arbitrary executables.
    for i,part in enumerate(parts):
        if part.startswith('OpenAI.CodexPrimaryRuntime.v') or (i and parts[i-1]=='documents' and re.fullmatch(r'\d+(?:\.\d+)+',part)):
            parent=Path(*parts[:i]);pattern='OpenAI.CodexPrimaryRuntime.v*' if part.startswith('OpenAI.') else '*'
            try:
                candidates=sorted(parent.glob(pattern),key=lambda x:tuple(int(n) for n in re.findall(r'\d+',x.name)),reverse=True)
                for candidate in candidates[:20]:
                    target=candidate.joinpath(*parts[i+1:])
                    if target.exists():return str(target)
            except OSError:pass
    return str(p)

ROOT=Path(__file__).resolve().parents[1]


def runtime_paths():
    path=ROOT/'.artifact-runtime.json'
    config=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    config={k:_current_path(v) if k in {'docx_python','office_python','poppler','render_docx'} else v for k,v in config.items()}
    discovered=ROOT/'.artifact-runtime.discovered.json'
    # Host dependency discovery may expose exact paths while WindowsApps cannot
    # be enumerated. Keep discovered paths separate from the user's config.
    if discovered.is_file():
        known=json.loads(discovered.read_text(encoding='utf-8'))
        for key in ('docx_python','office_python','poppler','render_docx'):
            candidate=known.get(key)
            if (not config.get(key) or not Path(config[key]).exists()) and candidate and Path(candidate).exists():config[key]=candidate
    python=os.getenv('REPROPROOF_DOCX_PYTHON') or config.get('docx_python')
    if python and not Path(python).is_file():python=None
    if not python and importlib.util.find_spec('docx'):
        python=sys.executable
    return {**config,'docx_python':python,**{key:os.environ[variable] for key,variable in
        [('render_docx','REPROPROOF_RENDER_DOCX'),('poppler','REPROPROOF_POPPLER'),('office_python','REPROPROOF_OFFICE_PYTHON')]
        if os.environ.get(variable)}}


def tools_inventory():
    entries=[]
    entries.append({'name':'Verified Paper Figures','description':'真实 CSV/JSON → 独立统计与 Artist 核验 → PDF/PNG/SVG；方法章节 → 可编辑 draw.io。支持后台取消、恢复和论文模板；不使用图像生成模型。','kind':'scientific_tool','available':importlib.util.find_spec('matplotlib') is not None,'integrated':True})
    packages=[('numpy','数组与数值运算','https://github.com/numpy/numpy'),
              ('matplotlib','数据图表 PNG SVG PDF','https://github.com/matplotlib/matplotlib'),
              ('langgraph','有状态科研流程与检查点','https://github.com/langchain-ai/langgraph'),
              ('fastembed','本地向量嵌入','https://github.com/qdrant/fastembed'),
              ('pypdf','PDF提取与来源定位','https://github.com/py-pdf/pypdf'),
              ('mcp','标准MCP工具连接','https://github.com/modelcontextprotocol/python-sdk'),
              ('scipy','通用科学计算 尚未接入专用工具','https://github.com/scipy/scipy'),
              ('pandas','数据表分析 尚未接入专用工具','https://github.com/pandas-dev/pandas')]
    for name,description,url in packages:
        try:version=importlib.metadata.version(name);available=True
        except importlib.metadata.PackageNotFoundError:version=None;available=False
        entries.append({'name':name,'description':description,'kind':'open_source_library','available':available,'version':version,'source':url,
                        'integrated':available and name not in {'scipy','pandas'}})
    paths=runtime_paths()
    entries.append({'name':'python-docx','description':'论文Word导出 通过配置的文档运行时','kind':'open_source_library',
                    'available':bool(paths.get('docx_python') and Path(paths['docx_python']).is_file()),'integrated':True,'source':'https://github.com/python-openxml/python-docx'})
    visio=Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Microsoft Office/root/Office16/VISIO.EXE'
    powerpoint=Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Microsoft Office/root/Office16/POWERPNT.EXE'
    entries.append({'name':'MCP Scientific Figures','description':'神经网络架构、卫星场景；Python PNG/SVG/PDF、原生PPT与Visio；输出为示意图。','kind':'scientific_tool','available':importlib.util.find_spec('mcp') is not None,'integrated':True})
    entries.append({'name':'PowerPoint native drawing','description':'保留可编辑文字与形状；可直接复制已登记PPT模板页面。','kind':'desktop_application','available':powerpoint.is_file(),'integrated':True})
    catalog=ROOT/'templates/diagrams/user-deep-learning/catalog.json'
    entries.append({'name':'User drawing template library','description':'已登记的用户PPT绘图模板；原件校验、页面复制、画布适配。','kind':'local_tool','available':catalog.is_file(),'integrated':True})
    entries.append({'name':'Microsoft Visio','description':'本机COM自动化与可编辑VSDX图稿','kind':'desktop_application','available':visio.is_file(),'integrated':True,'open_source':False})
    entries.append({'name':'XeLaTeX','description':'LaTeX PDF编译器','kind':'compiler','available':shutil.which('xelatex') is not None,'integrated':True})
    entries.append({'name':'Tectonic','description':'便携LaTeX编译器 已校验官方发布包','kind':'compiler','available':bool(shutil.which('tectonic') or (ROOT/'.tools/tectonic/tectonic.exe').is_file()),'integrated':True,'source':'https://github.com/tectonic-typesetting/tectonic'})
    return {'tools':entries,'note':'安装、接入与实际验证是不同状态；外部科研仓库不会被自动当作可信执行器。'}
