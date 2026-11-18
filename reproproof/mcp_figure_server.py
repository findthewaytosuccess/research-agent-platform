"""Local standard MCP server exposing only reviewed scientific illustration tools."""
import argparse
from pathlib import Path
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

def build_server(out):
    server=FastMCP('ReproProof scientific figures',log_level='ERROR')
    @server.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))
    def render_paper_figure(request:dict) -> dict:
        """Render real CSV/JSON measurements or source-grounded method graphs. Requires explicit units, metric/tolerance and panel definitions. Deterministic Matplotlib/SVG/draw.io only; no image generation, no fabricated data. Publishes checked PDF/PNG/SVG plus provenance. Inputs must be in this server's output or the project's public examples. Use the HTTP job API for cancellation/resume."""
        from .paper_figures.runner import run_figure,ROOT
        from .paper_figures.contracts import enforce_policy
        enforce_policy(request)
        for key in ('data_path','method_path','reference_image','experiment_bundle'):
            if request.get(key):
                path=Path(request[key]).resolve()
                if not path.is_relative_to(out.resolve()) and not path.is_relative_to(ROOT/'examples'):raise ValueError('Input is outside the MCP server scope.')
        return run_figure(request,out)
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=False))
    def figure_runtime_probe() -> dict:
        """Check local rendering interpreter availability without disclosing credentials."""
        import os,sys,importlib.util
        return {'python':sys.executable,'office_execution':'in_process_COM_with_explicit_CoInitialize','win32com_available':bool(importlib.util.find_spec('win32com')),
            'system_env_present':{k:bool(os.getenv(k)) for k in ('WINDIR','SYSTEMROOT','COMSPEC','TEMP','TMP','USERPROFILE','LOCALAPPDATA')}}
    @server.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))
    def render_scientific_figure(spec:dict,formats:list[str]=['python','pptx']) -> dict:
        """Create an illustrative neural-network architecture or satellite scene from a bounded JSON spec. Native PPTX/Visio exports are editable. Does not execute arbitrary code or validate scientific performance. Output paths are server-owned."""
        from .scientific_diagrams import create_scientific_figure
        import faulthandler
        out.mkdir(parents=True,exist_ok=True)
        with (out/'render-runtime-stack.log').open('w',encoding='utf-8') as log:
            faulthandler.dump_traceback_later(15,file=log)
            try:return create_scientific_figure(spec,out,formats,inprocess_office=True)
            finally:faulthandler.cancel_dump_traceback_later()
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=False))
    def scientific_figure_example(kind:str,language:str='en') -> dict:
        """Get a declared illustrative example for neural_network or satellite_scene, with its assumptions."""
        if kind not in {'neural_network','satellite_scene'} or language not in {'en','zh'}:raise ValueError('Unsupported example')
        from .scientific_diagrams import example
        return example(kind,language)
    @server.tool(annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=False))
    def list_drawing_templates() -> dict:
        """List locally registered PPTX drawing slides and native shape/picture inventory."""
        from .drawing_templates import catalog
        return catalog()
    @server.tool(annotations=ToolAnnotations(readOnlyHint=False,destructiveHint=False,openWorldHint=False))
    def use_drawing_template(slide:int,replacements:list[dict]=[]) -> dict:
        """Copy a slide from the registered user PPTX, preserving native groups, objects and source references. Optional replacements match exact full text fields. The original file is never changed."""
        from .drawing_templates import use_template
        return use_template(slide,out,replacements,inprocess_office=True)
    return server

if __name__=='__main__':
    # Initialize native numerical libraries on the main thread before starting
    # the asynchronous MCP server; lazy DLL loading inside a tool call can stall
    # on Windows. Thread limits are local to this renderer process.
    import os
    os.environ.setdefault('OPENBLAS_NUM_THREADS','1');os.environ.setdefault('OMP_NUM_THREADS','1')
    try:
        import matplotlib
        matplotlib.use('Agg')
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
    except ImportError:pass
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    build_server(a.out.resolve()).run(transport='stdio')
