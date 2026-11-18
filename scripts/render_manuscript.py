"""Use the packaged DOCX renderer with Word conversion on this Windows host.

The bundled Windows runtime contains Poppler and python-docx, but no LibreOffice.
Only convert_to_pdf is adapted; the packaged renderer rasterizes every page.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('input',type=Path);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--renderer',type=Path,required=True);parser.add_argument('--office-python',type=Path,required=True)
    parser.add_argument('--poppler',type=Path,required=True)
    args=parser.parse_args()
    spec=importlib.util.spec_from_file_location('bundled_render_docx',args.renderer)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    root=Path(__file__).resolve().parents[1]
    logs=[]
    def word_convert(doc_path,user_profile,convert_tmp_dir,stem,verbose):
        output=Path(convert_tmp_dir)/(stem+'.pdf')
        command=[str(args.office_python),str(root/'reproproof/office_render_worker.py'),'--input',doc_path,'--output',str(output)]
        result=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        logs.append({'backend':'Word COM','exit_code':result.returncode,'stdout':result.stdout,'stderr':result.stderr})
        return (str(output) if result.returncode==0 and output.is_file() else '',result.stdout+result.stderr)
    module.convert_to_pdf=word_convert
    os.environ['PATH']=str(args.poppler)+os.pathsep+os.environ.get('PATH','')
    args.out.mkdir(parents=True,exist_ok=True)
    try:
        pages=module.rasterize(str(args.input.resolve()),str(args.out.resolve()),144,False,True)
        data={'status':'rendered_pending_visual_review','renderer':str(args.renderer),'conversion_backend':'Microsoft Word COM',
              'pages':list(pages),'logs':logs,'input_docx_sha256':hashlib.sha256(args.input.read_bytes()).hexdigest(),
              'input_docx_path':str(args.input.resolve()),
              'output_pdf_sha256':hashlib.sha256((args.out/(args.input.stem+'.pdf')).read_bytes()).hexdigest()}
        (args.out/'render-manifest.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'pages':len(pages),'output':str(args.out.resolve())}))
    except Exception:
        (args.out/'render-errors.json').write_text(json.dumps(logs,ensure_ascii=False,indent=2),encoding='utf-8')
        raise


if __name__=='__main__':main()
