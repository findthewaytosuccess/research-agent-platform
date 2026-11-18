"""Native editable Office shapes, restricted to a validated local scene file."""
import argparse
import json
import math
from pathlib import Path
import re
import time

def rgb(value):
    if not isinstance(value,str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}',value):raise ValueError('Invalid scene color')
    r,g,b=(int(value[i:i+2],16) for i in (1,3,5));return r+256*g+65536*b

def validate(scene):
    if not isinstance(scene,dict) or scene.get('width')!=13.333 or scene.get('height')!=7.5:raise ValueError('Unsupported canvas')
    if not isinstance(scene.get('items'),list) or len(scene['items'])>400:raise ValueError('Scene budget exceeded')
    for p in scene['items']:
        if p.get('type') not in {'rect','ellipse','text','line'}:raise ValueError('Unsupported primitive')
        values=[v for k,v in p.items() if k in {'x','y','w','h','size','width'}]
        values += [x for point in p.get('points',[]) for x in point]
        if any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>100 for v in values):raise ValueError('Invalid geometry')
        if 'text' in p and (not isinstance(p['text'],str) or len(p['text'])>300):raise ValueError('Invalid text')
        for field in ('color','stroke','fill'):
            if p.get(field) and p[field]!='none':rgb(p[field])
    return scene

def main(argv=None):
    ap=argparse.ArgumentParser();ap.add_argument('--input',type=Path,required=True);ap.add_argument('--out',type=Path,required=True);ap.add_argument('--backend',choices=['pptx','visio'],required=True);a=ap.parse_args(argv)
    out=a.out.resolve();source=a.input.resolve()
    if source.parent!=out or source.stat().st_size>300000:raise ValueError('Scene must be a bounded file in the designated output directory')
    scene=validate(json.loads(source.read_text(encoding='utf-8')))
    import pythoncom,win32com.client
    pythoncom.CoInitialize();app=None;doc=None;owned=False;started=time.time();result={'status':'blocked','artifacts':{}}
    try:
        if a.backend=='pptx':
            app=win32com.client.DispatchEx('PowerPoint.Application')
            # Add only our new document; never open user presentations or macros.
            doc=app.Presentations.Add(False);doc.PageSetup.SlideWidth=scene['width']*72;doc.PageSetup.SlideHeight=scene['height']*72
            page=doc.Slides.Add(1,12)
        else:
            app=win32com.client.DispatchEx('Visio.InvisibleApp');app.Visible=False;doc=app.Documents.Add('');page=doc.Pages.Item(1)
            page.PageSheet.CellsU('PageWidth').ResultIU=scene['width'];page.PageSheet.CellsU('PageHeight').ResultIU=scene['height']
        try:
            import win32api,win32process
            hwnd=app.HWND if a.backend=='pptx' else app.WindowHandle32
            _,pid=win32process.GetWindowThreadProcessId(hwnd);handle=win32api.OpenProcess(0x0400|0x0010,False,pid)
            created=win32process.GetProcessTimes(handle)['CreationTime'].timestamp();image=win32process.GetModuleFileNameEx(handle,0);handle.Close()
            expected='powerpnt.exe' if a.backend=='pptx' else 'visio.exe'
            owned=started-1<=created<=time.time()+1 and image.lower().endswith('\\'+expected)
            (out/f'{a.backend}-instance.json').write_text(json.dumps({'windows_pid':pid,'created_at':created,'owns_new_process':owned}),encoding='utf-8')
        except Exception:pass
        count=0
        def viscolor(value):return 'RGB('+','.join(str(int(value[i:i+2],16)) for i in (1,3,5))+')'
        for p in scene['items']:
            kind=p['type']
            if kind=='line':
                for i,(left,right) in enumerate(zip(p['points'],p['points'][1:])):
                    if a.backend=='pptx':
                        shape=page.Shapes.AddConnector(1,left[0]*72,left[1]*72,right[0]*72,right[1]*72)
                        shape.Line.ForeColor.RGB=rgb(p['stroke']);shape.Line.Weight=p['width']
                        if p['dashed']:shape.Line.DashStyle=4
                        if p['arrow'] and i==len(p['points'])-2:shape.Line.EndArrowheadStyle=3
                    else:
                        shape=page.DrawLine(left[0],7.5-left[1],right[0],7.5-right[1]);shape.CellsU('LineColor').FormulaU=viscolor(p['stroke'])
                        shape.CellsU('LineWeight').FormulaU=str(p['width'])+' pt'
                        if p['dashed']:shape.CellsU('LinePattern').FormulaU='2'
                        if p['arrow'] and i==len(p['points'])-2:shape.CellsU('EndArrow').FormulaU='13'
                    count+=1
                continue
            x,y,w,h=p['x'],p['y'],p['w'],p['h']
            if a.backend=='pptx':
                if kind=='text':
                    shape=page.Shapes.AddTextbox(1,x*72,y*72,w*72,h*72)
                    frame=shape.TextFrame;frame.AutoSize=0;shape.TextFrame2.AutoSize=0;frame.MarginLeft=0;frame.MarginRight=0;frame.MarginTop=0;frame.MarginBottom=0;frame.VerticalAnchor=3;frame.WordWrap=False
                    frame.TextRange.Text=p['text'];frame.TextRange.Font.Name='Arial';frame.TextRange.Font.NameFarEast='Microsoft YaHei'
                    frame.TextRange.Font.Size=p['size'];frame.TextRange.Font.Bold=-1 if p['bold'] else 0;frame.TextRange.Font.Color.RGB=rgb(p['color'])
                    frame.TextRange.ParagraphFormat.Alignment=1 if p['align']=='left' else 2
                    shape.Fill.Visible=0;shape.Line.Visible=0
                else:
                    shape=page.Shapes.AddShape(9 if kind=='ellipse' else 1,x*72,y*72,w*72,h*72)
                    shape.Fill.Visible=0 if p['fill']=='none' else -1
                    if p['fill']!='none':shape.Fill.Solid();shape.Fill.ForeColor.RGB=rgb(p['fill'])
                    shape.Line.Visible=0 if p['stroke']=='none' else -1
                    if p['stroke']!='none':shape.Line.ForeColor.RGB=rgb(p['stroke']);shape.Line.Weight=1.1
            else:
                shape=(page.DrawOval if kind=='ellipse' else page.DrawRectangle)(x,7.5-y-h,x+w,7.5-y)
                shape.CellsU('FillPattern').FormulaU='0' if p['fill']=='none' else '1'
                if p['fill']!='none':shape.CellsU('FillForegnd').FormulaU=viscolor(p['fill'])
                shape.CellsU('LinePattern').FormulaU='0' if p['stroke']=='none' or kind=='text' else '1'
                if p['stroke']!='none':shape.CellsU('LineColor').FormulaU=viscolor(p['stroke'])
                if kind=='text':
                    shape.Text=p['text'];shape.CellsU('Char.Font').FormulaU=str(doc.Fonts.Item('Arial').ID)
                    shape.CellsU('Char.AsianFont').FormulaU=str(doc.Fonts.Item('微软雅黑').ID)
                    shape.CellsU('Char.Size').FormulaU=str(p['size'])+' pt';shape.CellsU('Char.Color').FormulaU=viscolor(p['color'])
                    shape.CellsU('Char.Style').FormulaU='1' if p['bold'] else '0';shape.CellsU('Para.HorzAlign').FormulaU='0' if p['align']=='left' else '1'
                    shape.CellsU('VerticalAlign').FormulaU='1'
                    for side in ('Left','Right','Top','Bottom'):shape.CellsU(side+'Margin').FormulaU='0 pt'
            count+=1
        if a.backend=='pptx':
            doc.SaveAs(str(out/'diagram.pptx'),24);page.Export(str(out/'powerpoint-preview.png'),'PNG',1920,1080)
            doc.SaveAs(str(out/'powerpoint-render.pdf'),32)
            artifacts={'pptx':str(out/'diagram.pptx'),'pptx_preview':str(out/'powerpoint-preview.png'),'pptx_pdf':str(out/'powerpoint-render.pdf')}
        else:
            doc.SaveAs(str(out/'diagram.vsdx'));page.Export(str(out/'visio-preview.png'));page.Export(str(out/'visio-export.svg'))
            artifacts={'vsdx':str(out/'diagram.vsdx'),'visio_preview':str(out/'visio-preview.png'),'visio_svg':str(out/'visio-export.svg')}
        result={'status':'created','artifacts':artifacts,'native_shape_count':count,'application_version':str(app.Version),
                'editable_native_shapes':True,'scientific_status':'illustration_only'}
    except Exception as exc:
        result={'status':'blocked','reason':type(exc).__name__+': '+str(exc),'artifacts':{}}
    finally:
        (out/f'{a.backend}-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        if doc is not None:
            try:doc.Saved=True;doc.Close()
            except Exception:pass
        if app is not None and owned:
            try:app.Quit()
            except Exception:pass
        pythoncom.CoUninitialize()
    return 0 if result['status']=='created' else 2

if __name__=='__main__':raise SystemExit(main())
