"""Register and preview a user-supplied PPTX without modifying the original."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import zipfile
import xml.etree.ElementTree as ET

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
    out=a.out.resolve();out.mkdir(parents=True,exist_ok=False)
    ns={'a':'http://schemas.openxmlformats.org/drawingml/2006/main','p':'http://schemas.openxmlformats.org/presentationml/2006/main'};slides=[]
    with zipfile.ZipFile(a.source) as z:
        if any('vbaProject' in n or '/activeX/' in n for n in z.namelist()):raise ValueError('Macro/ActiveX templates are not supported')
        size=ET.fromstring(z.read('ppt/presentation.xml')).find('p:sldSz',ns).attrib
        for name in sorted([n for n in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+.xml',n)],key=lambda n:int(re.search(r'slide(\d+)',n)[1])):
            root=ET.fromstring(z.read(name));texts=[e.text for e in root.findall('.//a:t',ns) if e.text]
            slides.append({'slide':int(re.search(r'slide(\d+)',name)[1]),'text':' | '.join(texts),'native_shapes':len(root.findall('.//p:sp',ns)),
                           'groups':len(root.findall('.//p:grpSp',ns)),'pictures':len(root.findall('.//p:pic',ns))})
    shutil.copyfile(a.source,out/'original.pptx')
    catalog={'id':'user-deep-learning','original_name':a.source.name,'sha256':hashlib.sha256(a.source.read_bytes()).hexdigest(),
             'size_emu':size,'slides':slides,'usage':'Native slide copy; preserve original references. Example parameters are not user experiment data.'}
    (out/'catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2),encoding='utf-8')
    import pythoncom,win32com.client
    pythoncom.CoInitialize();app=win32com.client.DispatchEx('PowerPoint.Application');app.AutomationSecurity=3;doc=None
    try:
        doc=app.Presentations.Open(str((out/'original.pptx')),ReadOnly=True,WithWindow=False)
        preview=out/'preview';preview.mkdir()
        for i in range(1,doc.Slides.Count+1):
            doc.Slides.Item(i).Export(str(preview/f'slide-{i:02d}.png'),'PNG',640,360)
            if i%10==0:print('Rendered '+str(i)+' slides',flush=True)
    finally:
        if doc is not None:doc.Close()
        # PowerPoint may reuse an existing user's process; close only our document.
        pythoncom.CoUninitialize()
    print(json.dumps({'template':str(out),'slides':len(slides),'sha256':catalog['sha256']}),flush=True)

if __name__=='__main__':main()
