"""Create a new editable Visio drawing in a dedicated invisible COM instance.

Accepts only the declarative, prevalidated figure spec. Never opens user documents
or executes document macros, addons, generated code or arbitrary formulas.
"""
import argparse
import json
from pathlib import Path
import sys
import time


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--spec",type=Path,required=True)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    out=args.out.resolve()
    if not out.is_dir() or args.spec.resolve().parent != out:
        raise ValueError("Visio spec must be in the designated output directory")
    raw=args.spec.read_bytes()
    if len(raw)>100000:raise ValueError("diagram specification too large")
    data=json.loads(raw)
    spec,layout=data["spec"],data["layout"]
    if not isinstance(spec.get("nodes"),list) or not 1<=len(spec["nodes"])<=16 or len(spec.get("edges",[]))>40:
        raise ValueError("diagram budget exceeded")
    app,doc=None,None
    started=time.time()
    import pythoncom
    pythoncom.CoInitialize()
    result={"status":"blocked"}
    try:
        import win32com.client
        app=win32com.client.DispatchEx("Visio.InvisibleApp")
        app.Visible=False
        ownership={"instance_id":int(app.ProcessID),"windows_pid":None,"created_at":None,"owns_new_process":False}
        try:
            import win32api,win32process
            _,pid=win32process.GetWindowThreadProcessId(app.WindowHandle32)
            handle=win32api.OpenProcess(0x0400|0x0010,False,pid)
            created=win32process.GetProcessTimes(handle)["CreationTime"].timestamp()
            image=win32process.GetModuleFileNameEx(handle,0)
            handle.Close()
            ownership.update(windows_pid=pid,created_at=created,
                             owns_new_process=started-1<=created<=time.time()+1 and image.lower().endswith("\\visio.exe"))
        except Exception:
            pass
        # The Visio instance identifier is NOT an OS process identifier.
        (out/"visio-instance.json").write_text(json.dumps(ownership),encoding="utf-8")
        doc=app.Documents.Add("")
        requested=layout.get('font_profile',{'id':'simsun-three-line','latin':'Times New Roman','cjk':'SimSun'})
        # Visio exposes legacy Chinese families by localized names. These are
        # aliases for the requested family, never substitutes for missing fonts.
        aliases={'SimSun':['SimSun','宋体'],'宋体':['宋体','SimSun'],
                 'Microsoft YaHei':['Microsoft YaHei','微软雅黑'],'微软雅黑':['微软雅黑','Microsoft YaHei']}
        def resolve_font(kind):
            for name in aliases.get(requested[kind],[requested[kind]]):
                try:
                    face=doc.Fonts.Item(name)
                    return {'requested':requested[kind],'family':str(face.Name),'id':int(face.ID),
                            'resolved_alias':name,'fallback':False}
                except Exception:
                    continue
            raise ValueError('A required diagram font is unavailable: '+kind)
        fonts={'latin':resolve_font('latin'),'cjk':resolve_font('cjk')}
        def apply_fonts(shape):
            shape.CellsU('Char.Font').FormulaU=str(fonts['latin']['id'])
            shape.CellsU('Char.AsianFont').FormulaU=str(fonts['cjk']['id'])
            shape.CellsU('Char.LangID').FormulaU='2052'
        page=doc.Pages.Item(1)
        page.Name="Research workflow"
        page.PageSheet.CellsU("PageWidth").ResultIU=layout["width"]
        page.PageSheet.CellsU("PageHeight").ResultIU=layout["height"]
        title=page.DrawRectangle(.35,layout["height"]-.65,layout["width"]-.35,layout["height"]-.15)
        title.Text=spec.get("title","")
        title.CellsU("LinePattern").FormulaU="0"
        title.CellsU("FillPattern").FormulaU="0"
        title.CellsU("Char.Size").FormulaU=f"{layout.get('title_font_points',22)} pt"
        apply_fonts(title)
        title.CellsU("Char.Color").FormulaU="RGB(0,0,0)"
        shapes={}
        for node in spec["nodes"]:
            p=layout["positions"][node["id"]]
            shape=page.DrawRectangle(p["x"]-p["width"]/2,p["y"]-p["height"]/2,p["x"]+p["width"]/2,p["y"]+p["height"]/2)
            shape.Text="\n".join(p.get("text_lines",[node["label"]]))
            shape.NameU="Node_"+node["id"]
            shape.CellsU("FillForegnd").FormulaU="RGB(238,245,241)"
            shape.CellsU("LineColor").FormulaU="RGB(86,136,117)"
            shape.CellsU("LineWeight").FormulaU="1 pt"
            shape.CellsU("Char.Size").FormulaU=f"{p.get('font_points',16)} pt"
            shape.CellsU("Para.SpLine").FormulaU=f"{p.get('line_pitch',.30)*72} pt"
            apply_fonts(shape)
            shape.CellsU("Char.Color").FormulaU="RGB(33,60,51)"
            shape.CellsU("Para.HorzAlign").FormulaU="1"
            shape.CellsU("VerticalAlign").FormulaU="1"
            shapes[node["id"]]=shape
        for edge in spec["edges"]:
            source,target=shapes[edge["source"]],shapes[edge["target"]]
            p,q=layout["positions"][edge["source"]],layout["positions"][edge["target"]]
            x1,y1,x2,y2=p["x"],p["y"],q["x"],q["y"]
            if abs(y1-y2)<.1:
                d=1 if x2>x1 else -1
                x1+=d*p["width"]/2;x2-=d*q["width"]/2
            else:
                d=1 if y2>y1 else -1
                y1+=d*p["height"]/2;y2-=d*q["height"]/2
            connector=page.DrawLine(x1,y1,x2,y2)
            connector.CellsU("LineColor").FormulaU="RGB(111,130,124)"
            connector.CellsU("LineWeight").FormulaU="1 pt"
            connector.CellsU("EndArrow").FormulaU="13"
            if edge.get("label"):
                connector.Text=edge["label"]
                connector.CellsU("Char.Size").FormulaU=f"{layout.get('connector_font_points',11)} pt"
            apply_fonts(connector)
            # Endpoint gluing makes the connector follow later shape edits.
            connector.CellsU("BeginX").GlueToPos(source, 1 if x2>x1 and abs(y1-y2)<.1 else 0 if x2<x1 and abs(y1-y2)<.1 else .5,
                                                 .5 if abs(y1-y2)<.1 else 1 if y2>y1 else 0)
            connector.CellsU("EndX").GlueToPos(target, 0 if x2>x1 and abs(y1-y2)<.1 else 1 if x2<x1 and abs(y1-y2)<.1 else .5,
                                               .5 if abs(y1-y2)<.1 else 0 if y2>y1 else 1)
        doc.SaveAs(str(out/"diagram.vsdx"))
        page.Export(str(out/"diagram.svg"))
        page.Export(str(out/"diagram.png"))
        result={"status":"created","application_version":str(app.Version),"shape_count":int(page.Shapes.Count),
                "node_count":len(shapes),"edge_count":len(spec["edges"]),"instance_id":int(app.ProcessID),
                "windows_pid":ownership["windows_pid"],
                'typography':{'profile':requested.get('id'),'fonts':fonts,'asian_font_explicit':True}}
        print(json.dumps(result))
        return 0
    except Exception as exc:
        result={"status":"blocked","reason":"Visio automation failed: "+type(exc).__name__}
        print(json.dumps(result),file=sys.stderr)
        return 2
    finally:
        (out/"visio-result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        if doc is not None:
            try:
                doc.Saved=True
                doc.Close()
            except Exception:pass
        if app is not None:
            try:app.Quit()
            except Exception:pass
        pythoncom.CoUninitialize()


if __name__=="__main__":
    raise SystemExit(main())
