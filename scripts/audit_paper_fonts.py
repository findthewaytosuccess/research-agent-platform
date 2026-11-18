"""Inspect generated OOXML font overrides, PDF embedding and TeX warnings."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
import zipfile


def audit_docx(path):
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    themes=[];fonts=set()
    with zipfile.ZipFile(path) as z:
        for part in ('word/styles.xml','word/document.xml'):
            tree=ET.fromstring(z.read(part))
            for node in tree.findall('.//w:rFonts',ns):
                for key,value in node.attrib.items():
                    if 'theme' in key.lower():themes.append({'part':part,'attribute':key,'value':value})
                    elif key.split('}')[-1] in {'ascii','hAnsi','cs','eastAsia'}:fonts.add(value)
    return {'declared_fonts':sorted(fonts),'theme_overrides':themes,'docx_fonts_embedded':False}


def audit_pdf(path):
    from pypdf import PdfReader
    reader=PdfReader(path);rows={};seen=set()
    def resources(res):
        if not res:return
        res=res.get_object()
        for ref in (res.get('/Font') or {}).get_object().values() if res.get('/Font') else []:
            font=ref.get_object();name=str(font.get('/BaseFont','unknown'))
            descendants=font.get('/DescendantFonts') or [font]
            embedded=True
            for child in descendants:
                child=child.get_object();descriptor=child.get('/FontDescriptor')
                descriptor=descriptor.get_object() if descriptor else {}
                embedded &= (child.get('/Subtype')=='/Type3' or any(k in descriptor for k in ('/FontFile','/FontFile2','/FontFile3')))
            rows[name]={'name':name,'embedded':bool(embedded),'unicode_map':bool(font.get('/ToUnicode'))}
        xobjects=res.get('/XObject')
        if xobjects:
            for obj in xobjects.get_object().values():
                identity=(getattr(obj,'idnum',None),getattr(obj,'generation',None))
                if identity in seen:continue
                seen.add(identity);resources(obj.get_object().get('/Resources'))
    for page in reader.pages:resources(page.get('/Resources'))
    cjk_chars=sum(len(re.findall(r'[\u3400-\u9fff]',page.extract_text() or '')) for page in reader.pages)
    return {'pages':len(reader.pages),'fonts':list(rows.values()),'all_fonts_embedded':bool(rows) and all(f['embedded'] for f in rows.values()),
            'extractable_cjk_characters':cjk_chars,
            'note':'Font embedding checks cannot detect text converted to images or outlines; compare text extraction and page images.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--docx',type=Path);parser.add_argument('--pdf',type=Path,nargs='*',default=[])
    parser.add_argument('--latex-log',type=Path);parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();result={'visual_review_required':True,'files':{}}
    for path in ([args.docx] if args.docx else [])+args.pdf:
        result['files'][str(path.resolve())]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            **(audit_docx(path) if path.suffix=='.docx' else audit_pdf(path))}
    if args.latex_log:
        log=args.latex_log.read_text(encoding='utf-8',errors='replace')
        result['latex_font_warnings']=[line for line in log.splitlines() if re.search(r'Missing character|Font Warning|font shapes.*not available|font.*substitut',line,re.I)]
    result['passed']=not result.get('latex_font_warnings') and all(not info.get('theme_overrides') and info.get('all_fonts_embedded',True) for info in result['files'].values())
    args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':result['passed'],'report':str(args.out.resolve())}))
    return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
