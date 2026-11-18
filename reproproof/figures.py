"""Reviewed declarative figure tools; no generated Python or macros are executed."""
import csv
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid


MAX_POINTS = 10000
MAX_SOURCE_BYTES = 5 * 1024 * 1024
_ID = re.compile(r"[A-Za-z0-9_-]{1,60}\Z")


class FigureError(ValueError):
    pass


def tool_inventory():
    """Report installed packages separately from the reviewed callable tools."""
    import importlib.metadata
    import importlib.util
    packages=[]
    for name,module,role,integrated,url in [
        ("matplotlib","matplotlib","Scientific line/scatter/bar figures and reproduction plots",True,"https://github.com/matplotlib/matplotlib"),
        ("numpy","numpy","Numerical arrays used by embedding/scientific dependencies",True,"https://github.com/numpy/numpy"),
        ("langgraph","langgraph","Research workflow state graphs and checkpoints",True,"https://github.com/langchain-ai/langgraph"),
        ("fastembed","fastembed","Local neural embeddings",True,"https://github.com/qdrant/fastembed"),
        ("pypdf","pypdf","Paper PDF text and page extraction",True,"https://github.com/py-pdf/pypdf"),
        ("mcp","mcp","Standard MCP client and reviewed demo server",True,"https://github.com/modelcontextprotocol/python-sdk"),
        ("scipy","scipy","Not integrated as a callable scientific tool",False,"https://github.com/scipy/scipy"),
        ("pandas","pandas","Not integrated as a callable analysis tool",False,"https://github.com/pandas-dev/pandas"),
    ]:
        installed=importlib.util.find_spec(module) is not None
        try:version=importlib.metadata.version(name) if installed else None
        except importlib.metadata.PackageNotFoundError:version=None
        packages.append({"name":name,"installed":installed,"version":version,"integrated":integrated,
                         "role":role,"upstream":url})
    visio_paths=[Path(os.environ.get("PROGRAMFILES","C:/Program Files"))/"Microsoft Office/root/Office16/VISIO.EXE",
                 Path(os.environ.get("PROGRAMFILES(X86)","C:/Program Files (x86)"))/"Microsoft Office/root/Office16/VISIO.EXE"]
    native=any(p.is_file() for p in visio_paths) and importlib.util.find_spec("win32com") is not None
    return {"packages":packages,"operations":["plot.line","plot.scatter","plot.bar","diagram.svg","diagram.visio"],
            "visio":{"installation_detected":native,"integrated":True,"real_call_required_to_confirm_current_license":True,
                     "upstream":"https://learn.microsoft.com/en-us/office/vba/api/visio.invisibleapp"},
            "note":"Package availability is distinct from reviewed callable operations; upstream URLs do not mean entire repositories were imported or executed."}


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _text(value, name, maximum=300, empty=True):
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value or (not empty and not value.strip()):
        raise FigureError(name + " must be bounded text")
    return value.strip()


def _numbers(values, name):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_POINTS:
        raise FigureError(name + " must contain 1-10000 numeric values")
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
        raise FigureError(name + " values must be finite numbers, not booleans")
    return values.copy()


def _write(path, value):
    path.write_text(_json(value), encoding="utf-8")


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def normalize_plot(spec):
    allowed = {"kind", "title", "x_label", "y_label", "x_tick_labels", "series", "csv_path", "x_column", "y_column", "source_note"}
    if not isinstance(spec, dict) or set(spec) - allowed:
        raise FigureError("unsupported plot fields")
    kind = spec.get("kind", "line")
    if kind not in {"line", "scatter", "bar"}:
        raise FigureError("kind must be line, scatter or bar")
    result = {"kind": kind, "title": _text(spec.get("title", ""), "title"),
              "x_label": _text(spec.get("x_label", ""), "x_label"),
              "y_label": _text(spec.get("y_label", ""), "y_label"),
              "source_note": _text(spec.get("source_note", "User-supplied values; no synthetic observations added."), "source_note", 1000)}
    if "csv_path" in spec:
        if "series" in spec:
            raise FigureError("choose explicit series or CSV, not both")
        path = Path(_text(spec["csv_path"], "csv_path", 2000, False)).resolve()
        if not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
            raise FigureError("CSV must exist and be at most 5 MiB")
        raw = path.read_bytes()
        if len(raw) > MAX_SOURCE_BYTES:
            raise FigureError("CSV exceeds byte budget")
        x_column = _text(spec.get("x_column"), "x_column", 100, False)
        y_column = _text(spec.get("y_column"), "y_column", 100, False)
        import io
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        if not rows.fieldnames or len(set(rows.fieldnames)) != len(rows.fieldnames) or not {x_column, y_column} <= set(rows.fieldnames):
            raise FigureError("CSV is missing selected columns or has duplicate headers")
        xs, ys = [], []
        for row in rows:
            if len(xs) >= MAX_POINTS:
                raise FigureError("CSV exceeds 10000 rows")
            try:
                xs.append(float(row[x_column])); ys.append(float(row[y_column]))
            except (TypeError, ValueError):
                raise FigureError("CSV selected columns must contain complete numeric values") from None
        series = [{"label": y_column, "x": xs, "y": ys}]
        result["source"] = {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "x_column": x_column, "y_column": y_column}
    else:
        if "x_column" in spec or "y_column" in spec:
            raise FigureError("CSV columns require csv_path")
        series = spec.get("series")
        result["source"] = {"kind": "explicit_numeric_series"}
    if not isinstance(series, list) or not 1 <= len(series) <= 12:
        raise FigureError("provide one to twelve series")
    clean, count = [], 0
    for row in series:
        if not isinstance(row, dict) or set(row) - {"label", "x", "y", "y_error"}:
            raise FigureError("unsupported series fields")
        xs, ys = _numbers(row.get("x"), "x"), _numbers(row.get("y"), "y")
        if len(xs) != len(ys):
            raise FigureError("x and y lengths differ")
        count += len(xs)
        item = {"label": _text(row.get("label", ""), "series label", 100), "x": xs, "y": ys}
        if "y_error" in row:
            errs = _numbers(row["y_error"], "y_error")
            if len(errs) != len(ys) or min(errs) < 0:
                raise FigureError("y_error must be nonnegative with the same length as y")
            item["y_error"] = errs
        clean.append(item)
    if count > MAX_POINTS:
        raise FigureError("combined series exceeds 10000 points")
    result["series"] = clean
    if "x_tick_labels" in spec:
        labels=spec["x_tick_labels"]
        if not isinstance(labels,list) or len(labels)>30 or len(labels)!=len(clean[0]["x"]) or any(row["x"]!=clean[0]["x"] for row in clean):
            raise FigureError("x_tick_labels requires at most thirty labels and shared matching x positions")
        result["x_tick_labels"]=[_text(label,"x tick label",80,False) for label in labels]
    result["point_count"] = count
    return result


def create_plot(spec, out, *, font_profile_name=None):
    """Render actual supplied values to PNG/SVG/PDF and preserve the source spec."""
    if isinstance(spec,dict) and (spec.get('kind') in {'statistical','method'} or 'panels' in spec):
        from .paper_figures import run_figure
        return run_figure(spec,out)
    normalized = normalize_plot(spec)
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    import matplotlib
    import matplotlib.font_manager as font_manager
    from .typography import font_profile, font_preflight
    profile = font_profile(font_profile_name)
    # Refresh newly registered project fonts in this process, avoiding a stale
    # Matplotlib disk cache after the desktop font installer has completed.
    checked = font_preflight(profile)
    for name in (profile['heading_latin'], profile['heading_cjk']):
        path = checked['fonts'].get(name)
        if path:
            font_manager.fontManager.addfont(path)
    def resolve_font(candidates):
        for family in dict.fromkeys(candidates):
            try:
                path = font_manager.findfont(font_manager.FontProperties(family=[family]),fallback_to_default=False)
                return {'requested':candidates[0], 'family':font_manager.FontProperties(fname=path).get_name(),
                        'path':path, 'sha256':_hash(path), 'fallback':family != candidates[0]}
            except ValueError:
                continue
        raise FigureError('No usable figure font is installed.')
    fonts = {'latin':resolve_font([profile['heading_latin'],'DejaVu Sans']),
             'cjk':resolve_font([profile['heading_cjk'],'Microsoft YaHei','DejaVu Sans'])}
    dest = Path(out).resolve() / ("figure-" + uuid.uuid4().hex)
    dest.mkdir(parents=True, exist_ok=False)
    font = font_manager.FontProperties(family=list(dict.fromkeys(f['family'] for f in fonts.values())))
    figure = Figure(figsize=(7.3, 4.6), dpi=180, layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots()
    palette = ["#287a72", "#d85745", "#596579", "#a27eb6", "#d59c35", "#448cc2"]
    for index, row in enumerate(normalized["series"]):
        options = {"label": row["label"] or None, "color": palette[index % len(palette)]}
        plotted_x=row["x"]
        if normalized["kind"] == "line":
            axes.plot(row["x"], row["y"], linewidth=1.8, **options)
        elif normalized["kind"] == "scatter":
            axes.scatter(row["x"], row["y"], s=22, alpha=.85, **options)
        else:
            width = .8 / len(normalized["series"])
            xs = [v + (index - (len(normalized["series"])-1)/2)*width for v in row["x"]]
            plotted_x=xs
            axes.bar(xs, row["y"], width=width, **options)
        if "y_error" in row:
            axes.errorbar(plotted_x, row["y"], yerr=row["y_error"], fmt="none", color=options["color"], capsize=3)
    axes.set_title(normalized["title"], fontproperties=font, fontsize=13, pad=12, color="#000000")
    axes.set_xlabel(normalized["x_label"], fontproperties=font)
    axes.set_ylabel(normalized["y_label"], fontproperties=font)
    if "x_tick_labels" in normalized:
        axes.set_xticks(normalized["series"][0]["x"],normalized["x_tick_labels"])
    for tick in axes.get_xticklabels()+axes.get_yticklabels():
        tick.set_fontproperties(font)
    if any(row["label"] for row in normalized["series"]):
        axes.legend(prop=font, frameon=False)
    axes.grid(axis="both" if normalized["kind"] != "bar" else "y", alpha=.18)
    axes.spines["right"].set_visible(False); axes.spines["top"].set_visible(False)
    # Embed vector glyphs in shareable exports instead of relying on the
    # recipient's browser/OS to substitute the requested font family.
    with matplotlib.rc_context({'pdf.fonttype':42,'ps.fonttype':42,'svg.fonttype':'path'}):
        for extension in ("png", "svg", "pdf"):
            figure.savefig(dest / ("figure." + extension), dpi=300)
    figure.clear()
    normalized.update(schema_version=1, engine="matplotlib", engine_version=matplotlib.__version__,
                      data_status="supplied_observations", scientific_status="not_independently_verified",
                      typography={'profile':profile['id'],'fonts':fonts,'svg_text':'glyph_paths','pdf_fonttype':42})
    _write(dest / "figure.json", normalized)
    files = {p.name: _hash(p) for p in dest.iterdir() if p.is_file()}
    _write(dest / "figure-manifest.json", {"schema_version": 1, "files": files})
    return {"status": "created", "engine": "matplotlib", "run_dir": str(dest),
            "artifacts": {"png": str(dest / "figure.png"), "svg": str(dest / "figure.svg"), "pdf": str(dest / "figure.pdf"),
                          "spec": str(dest / "figure.json"), "manifest": str(dest / "figure-manifest.json")},
            "point_count": normalized["point_count"], "scientific_status": "not_independently_verified"}


def normalize_diagram(spec):
    if not isinstance(spec, dict) or set(spec) - {"title", "nodes", "edges"}:
        raise FigureError("diagram supports only title, nodes and edges")
    nodes, edges = spec.get("nodes"), spec.get("edges", [])
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 16 or not isinstance(edges, list) or len(edges) > 40:
        raise FigureError("diagram supports 1-16 nodes and at most 40 edges")
    seen, clean_nodes, clean_edges = set(), [], []
    for node in nodes:
        if not isinstance(node, dict) or set(node) != {"id", "label"} or not isinstance(node["id"], str) or not _ID.fullmatch(node["id"]):
            raise FigureError("node requires a safe id and label")
        if node["id"] in seen:
            raise FigureError("node ids must be unique")
        seen.add(node["id"])
        clean_nodes.append({"id": node["id"], "label": _text(node["label"], "node label", 120, False)})
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) - {"source", "target", "label"} or not isinstance(edge.get("source"), str) or not isinstance(edge.get("target"), str):
            raise FigureError("edge requires source and target")
        if edge["source"] not in seen or edge["target"] not in seen or edge["source"] == edge["target"]:
            raise FigureError("edge must join two distinct declared nodes")
        clean_edges.append({"source": edge["source"], "target": edge["target"], "label": _text(edge.get("label", ""), "edge label", 80)})
    return {"title": _text(spec.get("title", "Research workflow"), "title"), "nodes": clean_nodes, "edges": clean_edges}


def diagram_layout(spec):
    """A serpentine layout in inches; nodes remain editable independent shapes."""
    columns = min(4, len(spec["nodes"]))
    if len(spec["nodes"]) in {5, 6}:
        columns = 3
    rows = math.ceil(len(spec["nodes"]) / columns)
    import textwrap
    import unicodedata
    font_points, line_pitch = 16, .30
    # A figure is commonly reduced to a 6.5-inch text column. Use larger native
    # text and deliberate wrapping, then split unusually wide Latin words rather
    # than shrinking all labels to unreadable sizes.
    def em_width(char):
        if unicodedata.east_asian_width(char) in {"W", "F"}:
            return 1.0
        if char in "WM@#%&": return 1.0
        if char in "mw": return .85
        if char in "ilIjtfr1|.,:;!'": return .32
        if char.isspace(): return .28
        return .7 if char.isupper() else .56
    def wrap_label(label):
        limit=(2.15-.22)*72/font_points
        lines=[]
        for line in textwrap.wrap(label,width=18 if label.isascii() else 8) or [label]:
            current=""; width=0.0
            for char in line:
                char_width=em_width(char)
                if current and width+char_width>limit:
                    lines.append(current.rstrip()); current=""; width=0.0
                current+=char; width+=char_width
            if current.strip(): lines.append(current.strip())
        return lines
    wrapped = {n["id"]: wrap_label(n["label"]) for n in spec["nodes"]}
    node_height = max(1.0, max(len(lines) for lines in wrapped.values()) * line_pitch + .25)
    row_pitch = node_height + .9
    positions = {}
    for i, node in enumerate(spec["nodes"]):
        row, column = divmod(i, columns)
        if row % 2:
            column = columns - 1 - column
        positions[node["id"]] = {"x": 1.7 + column * 2.55, "y": .8 + node_height / 2 + (rows-1-row) * row_pitch,
                                  "width": 2.15, "height": node_height, "text_lines": wrapped[node["id"]],
                                  "font_points": font_points, "line_pitch": line_pitch}
    return {"width": max(5, columns * 2.55 + .6), "height": max(3.4, rows * row_pitch + 1.3),
            "title_font_points":22,"connector_font_points":11,"positions": positions}


def _svg(spec, layout):
    width, height, scale = layout["width"], layout["height"], 100
    from .typography import font_profile
    profile=layout.get('font_profile') or {'latin':font_profile()['heading_latin'],'cjk':font_profile()['heading_cjk']}
    family=html.escape(profile['latin']+','+profile['cjk']+',Microsoft YaHei,sans-serif',quote=True)
    def point(node):
        p=layout["positions"][node]
        return p["x"]*scale,(height-p["y"])*scale
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width*scale}" height="{height*scale}" viewBox="0 0 {width*scale} {height*scale}">',
           '<defs><marker id="arrow" markerWidth="9" markerHeight="7" refX="8" refY="3.5" orient="auto"><path d="M0 0L9 3.5L0 7Z" fill="#6f827c"/></marker></defs>',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="{width*scale/2}" y="43" text-anchor="middle" font-family="{family}" font-size="{layout["title_font_points"]*scale/72:.2f}" fill="#000000">{html.escape(spec["title"])}</text>']
    for edge in spec["edges"]:
        a,b=layout["positions"][edge["source"]],layout["positions"][edge["target"]]
        x1,y1=point(edge["source"]);x2,y2=point(edge["target"])
        if abs(a["y"]-b["y"]) < .1:
            d=1 if x2>x1 else -1;x1+=d*a["width"]*scale/2;x2-=d*b["width"]*scale/2
        else:
            d=1 if y2>y1 else -1;y1+=d*a["height"]*scale/2;y2-=d*b["height"]*scale/2
        parts.append(f'<path d="M{x1} {y1}L{x2} {y2}" fill="none" stroke="#6f827c" stroke-width="2" marker-end="url(#arrow)"/>')
        if edge["label"]:
            parts.append(f'<text x="{(x1+x2)/2}" y="{(y1+y2)/2-8}" text-anchor="middle" font-family="{family}" font-size="{layout["connector_font_points"]*scale/72:.2f}">{html.escape(edge["label"])}</text>')
    for node in spec["nodes"]:
        p=layout["positions"][node["id"]];x,y=point(node["id"])
        parts.append(f'<rect x="{x-p["width"]*scale/2}" y="{y-p["height"]*scale/2}" width="{p["width"]*scale}" height="{p["height"]*scale}" rx="10" fill="#eef5f1" stroke="#568875" stroke-width="1.5"/>')
        text_lines=p["text_lines"]
        for i,line in enumerate(text_lines):
            parts.append(f'<text x="{x}" y="{y+(i-(len(text_lines)-1)/2)*p["line_pitch"]*scale+7}" text-anchor="middle" font-family="{family}" font-size="{p["font_points"]*scale/72:.2f}" fill="#213c33">{html.escape(line)}</text>')
    return "\n".join(parts+["</svg>"])


def create_diagram(spec, out, engine="svg", *, font_profile_name=None):
    if engine not in {"svg", "visio"}:
        raise FigureError("diagram engine must be svg or visio")
    normalized=normalize_diagram(spec)
    layout=diagram_layout(normalized)
    from .typography import font_profile
    profile=font_profile(font_profile_name)
    layout['font_profile']={'id':profile['id'],'latin':profile['heading_latin'],'cjk':profile['heading_cjk']}
    dest=Path(out).resolve()/("diagram-"+uuid.uuid4().hex);dest.mkdir(parents=True,exist_ok=False)
    _write(dest/"diagram.json",{"schema_version":1,"engine_requested":engine,"spec":normalized,"layout":layout})
    artifacts={"spec":str(dest/"diagram.json")}
    if engine=="svg":
        (dest/"diagram.svg").write_text(_svg(normalized,layout),encoding="utf-8")
        artifacts["svg"]=str(dest/"diagram.svg")
        result={"status":"created","engine":"native_svg","run_dir":str(dest),"artifacts":artifacts,
                'typography':{'profile':layout['font_profile'],'resolution':'viewer font availability; SVG fonts are not embedded'}}
    else:
        worker=Path(__file__).with_name("visio_worker.py")
        env={key:os.environ[key] for key in ("SYSTEMROOT","WINDIR","COMSPEC","TEMP","TMP","PATH","APPDATA","LOCALAPPDATA","USERPROFILE") if key in os.environ}
        env.update(PYTHONUTF8="1",PYTHONIOENCODING="utf-8")
        command=[sys.executable,"-I",str(worker),"--spec",str(dest/"diagram.json"),"--out",str(dest)]
        try:
            process=subprocess.run(command,cwd=dest,env=env,capture_output=True,timeout=60,
                                   creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            (dest/"visio.stdout.log").write_bytes(process.stdout)
            (dest/"visio.stderr.log").write_bytes(process.stderr)
            metadata=dest/"visio-result.json"
            native=json.loads(metadata.read_text(encoding="utf-8")) if metadata.exists() else {}
            if process.returncode or native.get("status")!="created":
                result={"status":"blocked","engine":"visio","run_dir":str(dest),"artifacts":artifacts,
                        "reason":native.get("reason","Visio worker failed; see local stderr log.")}
            else:
                for key,filename in (("vsdx","diagram.vsdx"),("svg","diagram.svg"),("png","diagram.png")):
                    target=dest/filename
                    if target.is_file():artifacts[key]=str(target)
                complete=all(key in artifacts and Path(artifacts[key]).stat().st_size > 0 for key in ("vsdx","svg","png"))
                result={"status":"created" if complete else "blocked","engine":"visio","run_dir":str(dest),"artifacts":artifacts,
                        "application_version":native.get("application_version"),"shape_count":native.get("shape_count"),
                        'typography':native.get('typography')}
                if not complete:result["reason"]="Visio returned without all required export files."
        except subprocess.TimeoutExpired:
            cleanup="not_confirmed"
            # Kill only a newly created OS process whose creation time and image
            # still match this worker's record. Never use Visio.ProcessID here:
            # Microsoft documents it as an internal identifier, not a Windows PID.
            try:
                info=json.loads((dest/"visio-instance.json").read_text(encoding="utf-8"))
                if info.get("owns_new_process"):
                    import win32api,win32process
                    handle=win32api.OpenProcess(0x0400|0x0010|0x0001,False,info["windows_pid"])
                    try:
                        created=win32process.GetProcessTimes(handle)["CreationTime"].timestamp()
                        image=win32process.GetModuleFileNameEx(handle,0)
                        if abs(created-info["created_at"])<.001 and image.lower().endswith("\\visio.exe"):
                            win32api.TerminateProcess(handle,1)
                            cleanup="terminated_owned_new_visio_process"
                    finally:handle.Close()
            except Exception:
                pass
            result={"status":"blocked","engine":"visio","run_dir":str(dest),"artifacts":artifacts,
                    "reason":"Visio operation exceeded the 60-second budget; no success was claimed.","cleanup":cleanup}
    result["scientific_status"]="diagram_only"
    files={p.name:_hash(p) for p in dest.iterdir() if p.is_file()}
    _write(dest/"diagram-manifest.json",{"schema_version":1,"status":result["status"],"files":files})
    artifacts["manifest"]=str(dest/"diagram-manifest.json")
    _write(dest/"figure-result.json",result)
    return result
