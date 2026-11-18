"""Copy a registered template slide through PowerPoint, retaining its native objects."""
import argparse
import json
from pathlib import Path

def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument('--template',type=Path,required=True);p.add_argument('--input',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args(argv)
    out=a.out.resolve()
    if a.input.resolve().parent!=out or a.input.stat().st_size>30000:raise ValueError('Invalid local request')
    spec=json.loads(a.input.read_text(encoding='utf-8'));result={'status':'blocked','artifacts':{}}
    def stage(name):(out/'office-stage.json').write_text(json.dumps({'stage':name}),encoding='utf-8')
    stage('import_com')
    import pythoncom,win32com.client
    pythoncom.CoInitialize();app=None;original=None;doc=None
    try:
        stage('start_powerpoint')
        app=win32com.client.DispatchEx('PowerPoint.Application');app.AutomationSecurity=3
        stage('open_template')
        original=app.Presentations.Open(str(a.template.resolve()),ReadOnly=True,WithWindow=False)
        width,height=original.PageSetup.SlideWidth,original.PageSetup.SlideHeight
        if not 1<=spec['slide']<=original.Slides.Count:raise ValueError('Invalid source slide')
        doc=app.Presentations.Add(False);doc.PageSetup.SlideWidth=width;doc.PageSetup.SlideHeight=height
        stage('copy_slide')
        doc.Slides.InsertFromFile(str(a.template.resolve()),0,spec['slide'],spec['slide']);slide=doc.Slides.Item(1)
        leaves=[]
        def visit(shape):
            if shape.Type==6:
                for i in range(1,shape.GroupItems.Count+1):visit(shape.GroupItems.Item(i))
            else:leaves.append(shape)
        for i in range(1,slide.Shapes.Count+1):visit(slide.Shapes.Item(i))
        applied=[]
        for replacement in spec['replacements']:
            hits=0
            for shape in leaves:
                if shape.HasTextFrame and shape.TextFrame.HasText:
                    # Exact full text-field matches avoid accidental changes to scientific symbols.
                    if shape.TextFrame.TextRange.Text.strip()==replacement['old']:
                        shape.TextFrame.TextRange.Text=replacement['new'];hits+=1
            applied.append({**replacement,'matched_fields':hits})
        if any(x['matched_fields']==0 for x in applied):raise ValueError('One or more requested template labels were not found; original retained.')
        bbox={'left':min(float(s.Left) for s in [slide.Shapes.Item(i) for i in range(1,slide.Shapes.Count+1)]),
              'top':min(float(s.Top) for s in [slide.Shapes.Item(i) for i in range(1,slide.Shapes.Count+1)]),
              'right':max(float(s.Left+s.Width) for s in [slide.Shapes.Item(i) for i in range(1,slide.Shapes.Count+1)]),
              'bottom':max(float(s.Top+s.Height) for s in [slide.Shapes.Item(i) for i in range(1,slide.Shapes.Count+1)])}
        fitted=False
        if bbox['left']<12 or bbox['top']<12 or bbox['right']>width-12 or bbox['bottom']>height-12:
            group=slide.Shapes.Range().Group() if slide.Shapes.Count>1 else slide.Shapes.Item(1)
            scale=min((width-36)/float(group.Width),(height-36)/float(group.Height))
            group.LockAspectRatio=-1;group.Width=float(group.Width)*scale
            group.Left=(width-group.Width)/2;group.Top=(height-group.Height)/2;fitted=True
        fitted_labels=0
        for shape in leaves:
            if shape.Type==17 and shape.HasTextFrame and shape.TextFrame.HasText:
                value=shape.TextFrame.TextRange.Text
                if len(value)<=160 and '\r' not in value and '\n' not in value:
                    # Existing short annotation boxes in the source can wrap a
                    # symbol/URL off-slide after a group resize. Keep them in box.
                    shape.TextFrame.WordWrap=0;shape.TextFrame2.AutoSize=2;fitted_labels+=1
        stage('save_and_render')
        doc.SaveAs(str(out/'diagram.pptx'),24);slide.Export(str(out/'figure.png'),'PNG',1920,1080);doc.SaveAs(str(out/'figure.pdf'),32)
        result={'status':'created','artifacts':{'pptx':str(out/'diagram.pptx'),'png':str(out/'figure.png'),'pdf':str(out/'figure.pdf')},
            'editable_native_shapes':True,'root_shape_count':int(slide.Shapes.Count),'leaf_shape_count':len(leaves),'replacements':applied,
            'application_version':str(app.Version),'copy_mode':'PowerPoint InsertFromFile','original_bounds':bbox,'fit_to_canvas':fitted,'short_annotation_fit_count':fitted_labels}
    except Exception as exc:result={'status':'blocked','artifacts':{},'reason':type(exc).__name__+': '+str(exc)}
    finally:
        (out/'pptx-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        for presentation in (doc,original):
            if presentation is not None:
                try:presentation.Close()
                except Exception:pass
        pythoncom.CoUninitialize()
    return 0 if result['status']=='created' else 2

if __name__=='__main__':raise SystemExit(main())
