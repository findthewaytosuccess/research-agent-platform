"""Fill pinned publisher styles without changing scientific manuscript content."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from .template_registry import get_template,unpack_original,digest
from .manuscript_export import validate_manuscript,latex_escape,_tex_prose,_bibtex,CITATION,_asset_location

def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def _header(p,stage,m,submission):
    name=p['id'];anon=stage=='review';title=_tex_prose(m['title']);authors='Anonymous Authors' if anon else ', '.join(latex_escape(x) for x in m['authors'])
    abstract=_tex_prose(m['abstract'])
    common=r'\usepackage[T1]{fontenc}\usepackage{graphicx,booktabs,array,amsmath,xcolor,hyperref}'+'\n'
    if name=='kdd-2026':common=common.replace(r'\usepackage[T1]{fontenc}','')
    if re.search(r'[\u3400-\u9fff]',json.dumps(m,ensure_ascii=False)):
        common+=r'\usepackage{xeCJK}\setCJKmainfont[BoldFont=SimSun,ItalicFont=SimSun,SmallCapsFont=SimSun]{SimSun}'+'\n'
        if name in {'ieee-transactions','acl-2026','cvpr-2026','neurips-2026','icml-2026'}:
            common+=r'\setmainfont{Times New Roman}\setsansfont{Arial}'+'\n'
    start=r'\begin{document}'+'\n'
    title_author=r'\title{'+title+'}\n'+r'\author{'+authors+'}\n'
    absenv=r'\begin{abstract}'+abstract+r'\end{abstract}'+'\n'
    if name=='ieee-transactions':return r'\RequirePackage[T1]{fontenc}\documentclass[journal]{IEEEtran}'+'\n'+common+start+title_author+r'\maketitle'+'\n'+absenv,'IEEEtran'
    if name=='acl-2026':return r'\documentclass[11pt]{article}'+'\n'+r'\usepackage['+('review' if anon else 'final')+r']{acl}\usepackage{times}'+'\n'+common+title_author+start+r'\maketitle'+'\n'+absenv,'acl_natbib'
    if name=='cvpr-2026':return r'\documentclass[10pt,twocolumn,letterpaper]{article}'+'\n'+r'\usepackage'+('[review]' if anon else '')+r'{cvpr}'+'\n'+common+r'\def\paperID{'+(submission or '00000')+r'}\def\confName{CVPR}\def\confYear{2026}'+'\n'+title_author+start+r'\maketitle'+'\n'+absenv,'ieeenat_fullname'
    if name=='neurips-2026':return r'\documentclass{article}'+'\n'+r'\usepackage['+('main' if anon else 'main,final')+r']{neurips_2026}'+'\n'+common+title_author+start+r'\maketitle'+'\n'+absenv,'plainnat'
    if name=='icml-2026':
        content=r'\icmltitlerunning{'+title+'}\n'+start+r'\twocolumn[\icmltitle{'+title+'}\n'+r'\begin{icmlauthorlist}\icmlauthor{'+authors+r'}{anon}\end{icmlauthorlist}\icmlaffiliation{anon}{Affiliation pending author review}'+(r'\icmlcorrespondingauthor{}{}' if anon else '')+r'\vskip 0.3in]'+'\n'+r'\printAffiliationsAndNotice{}'+'\n'+absenv
        return r'\documentclass{article}'+'\n'+r'\usepackage'+('' if anon else '[accepted]')+r'{icml2026}'+'\n'+common+content,'icml2026'
    if name=='kdd-2026':
        return r'\documentclass[sigconf'+(',anonymous,review' if anon else '')+r']{acmart}'+'\n'+common+r'\setcopyright{none}\settopmatter{printacmref=false}\acmDOI{}\acmISBN{}\acmConference[Submission draft]{Submission draft}{}{}'+'\n'+start+title_author+absenv+r'\maketitle'+'\n','ACM-Reference-Format'
    if name=='elsevier-elsarticle':return r'\documentclass[preprint,12pt]{elsarticle}'+'\n'+common+start+r'\begin{frontmatter}'+'\n'+title_author+absenv+r'\end{frontmatter}'+'\n','elsarticle-num'
    if name in {'elsevier-cas-sc','elsevier-cas-dc'}:
        cls='cas-dc' if name.endswith('-dc') else 'cas-sc'
        return r'\documentclass[a4paper,fleqn]{'+cls+'}\n'+common+r'\usepackage[numbers]{natbib}'+'\n'+start+r'\shorttitle{'+title+r'}\shortauthors{'+authors+'}\n'+title_author+absenv+r'\maketitle'+'\n','cas-model2-names'
    raise ValueError('Missing template adapter')

def _tex(m,p,stage,submission,assets):
    prefix,bib=_header(p,stage,m,submission);lines=[prefix]
    position='pos=htbp' if p['id'].startswith('elsevier-cas-') else 'htbp'
    def cell(text):return _tex_prose(text).replace(r'\_',r'\_\allowbreak{}')
    def put_assets(section):
        for i,t in enumerate(m['tables']):
            if _asset_location(m,t)!=section:continue
            width=max(.07,.9/len(t['headers'])-.035)
            lines.extend([r'\begin{table}['+position+r']\centering\small',r'\caption{'+_tex_prose(t['caption'])+r'}\label{tab:'+str(i+1)+'}',
                r'\begin{tabular}{'+''.join(r'>{\centering\arraybackslash}p{'+str(round(width,3))+r'\columnwidth}' for _ in t['headers'])+'}',r'\toprule',
                ' & '.join(cell(x) for x in t['headers'])+r'\\\midrule'])
            lines.extend(' & '.join(cell(x) for x in row)+r'\\' for row in t['rows'])
            lines.extend([r'\bottomrule\end{tabular}\end{table}'])
        for i,f in enumerate(m['figures']):
            if _asset_location(m,f)==section:lines.extend([r'\begin{figure}['+position+r']\centering',r'\includegraphics[width=\columnwidth,height='+str(f['max_height_inches'])+r'in,keepaspectratio]{'+assets['figure'][i]+'}',r'\caption{'+_tex_prose(f['caption'])+r'}\label{fig:'+str(i+1)+r'}\end{figure}'])
        for e in m['equations']:
            if _asset_location(m,e)==section:lines.extend([r'\begin{equation}',e['latex'],r'\end{equation}'])
    for section in m['sections']:
        if stage=='review' and re.search(r'acknowledg|致谢',section['heading'],re.I):continue
        lines.append(r'\section{'+_tex_prose(section['heading'])+'}')
        lines.extend(_tex_prose(x)+'\n' for x in section['paragraphs']);put_assets(section['heading'])
    put_assets(None)
    if m['references']:lines.extend([r'\bibliographystyle{'+bib+'}',r'\bibliography{references}'])
    if p['id']=='neurips-2026':lines.extend([r'\clearpage',r'\input{checklist.tex}'])
    lines.append(r'\end{document}')
    return '\n'.join(lines)+'\n'

def _word(m,original,out,stage,assets):
    from docx import Document
    from docx.shared import Inches,Pt
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from PIL import Image
    d=Document(original);body=d._element.body
    for child in list(body):
        if child.tag!=qn('w:sectPr'):body.remove(child)
    # Drop example biographies, footnotes, comments and media, not publisher styles.
    for key,rel in list(d.part.rels.items()):
        kind=rel.reltype.rsplit('/',1)[-1]
        if kind in {'footnotes','endnotes'}:
            from lxml import etree
            tree=etree.fromstring(rel.target_part.blob)
            for child in list(tree):
                if child.get(qn('w:type')) not in {'separator','continuationSeparator'}:tree.remove(child)
            rel.target_part._blob=etree.tostring(tree,xml_declaration=True,encoding='UTF-8',standalone=True)
            for rid in list(rel.target_part.rels):del rel.target_part.rels[rid]
        elif kind in {'image','oleObject','comments','commentsExtended','people','hyperlink','customXml'}:del d.part.rels[key]
    numbers={r['id']:str(i+1) for i,r in enumerate(m['references'])}
    def prose(text):return CITATION.sub(lambda x:'['+', '.join(numbers[k.strip()] for k in x.group(1).split(','))+']',text)
    d.add_paragraph(prose(m['title']),'Title')
    author=None
    if stage=='review':author=d.add_paragraph('Anonymous Authors','Authors')
    elif m['authors']:author=d.add_paragraph(', '.join(m['authors']),'Authors')
    if author is not None:
        # Adjacent identical frames flow as one title block. The original two
        # differently sized frames overlap when title length changes.
        frame=d.styles['Title']._element.find(qn('w:pPr')).find(qn('w:framePr'))
        author._p.get_or_add_pPr().append(copy.deepcopy(frame))
    for i,paragraph in enumerate(re.split(r'\n\s*\n',m['abstract'])):
        d.add_paragraph(('Abstract—' if i==0 else '')+prose(paragraph),'Abstract')
    def assets_for(section):
        for i,t in enumerate(m['tables']):
            if _asset_location(m,t)!=section:continue
            d.add_paragraph('TABLE '+str(i+1)+'\n'+prose(t['caption']),'Table Title')
            table=d.add_table(rows=1,cols=len(t['headers']));table.autofit=False
            for column in table.columns:column.width=Inches(3.5/len(t['headers']))
            borders=OxmlElement('w:tblBorders')
            for name in ('top','bottom'):
                line=OxmlElement('w:'+name);line.set(qn('w:val'),'single');line.set(qn('w:sz'),'6');borders.append(line)
            table._tbl.tblPr.append(borders)
            for index,values in enumerate([t['headers'],*t['rows']]):
                row=table.rows[0] if index==0 else table.add_row()
                for cell,text in zip(row.cells,values):
                    cell.width=Inches(3.5/len(values));cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER;cell.text=prose(text)
                    for para in cell.paragraphs:
                        para.alignment=WD_ALIGN_PARAGRAPH.CENTER;para.paragraph_format.space_after=Pt(2)
                        for run in para.runs:run.font.size=Pt(8)
                if index==0:
                    flag=OxmlElement('w:tblHeader');row._tr.get_or_add_trPr().append(flag)
                    for cell in row.cells:
                        cb=OxmlElement('w:tcBorders');line=OxmlElement('w:bottom')
                        line.set(qn('w:val'),'single');line.set(qn('w:sz'),'4');cb.append(line);cell._tc.get_or_add_tcPr().append(cb)
        for i,f in enumerate(m['figures']):
            if _asset_location(m,f)!=section:continue
            img=out/assets['figure'][i]
            with Image.open(img) as im:w,h=im.size
            scale=min(3.5/w,f['max_height_inches']/h)
            d.add_paragraph().add_run().add_picture(str(img),width=Inches(w*scale),height=Inches(h*scale))
            d.add_paragraph('Fig. '+str(i+1)+'. '+prose(f['caption']),'Figure Caption')
        for i,e in enumerate(m['equations']):
            if _asset_location(m,e)!=section:continue
            if not e['image_path']:raise ValueError('Word数学公式需要已渲染的公式图；不能把LaTeX源码当成公式。')
            d.add_picture(str(out/assets['equation'][i]),width=Inches(3.0))
    for section in m['sections']:
        if stage=='review' and re.search(r'acknowledg|致谢',section['heading'],re.I):continue
        d.add_paragraph(prose(section['heading']),'Heading 1')
        for para in section['paragraphs']:d.add_paragraph(prose(para),'Text')
        assets_for(section['heading'])
    assets_for(None)
    if m['references']:
        d.add_paragraph('References','Heading 1')
        for i,r in enumerate(m['references'],1):
            d.add_paragraph(f'[{i}] '+', '.join(r['authors'])+'. '+r['title']+'. '+str(r['year'] or '')+'. '+(r['doi'] or r['url'] or ''),'References')
    d.core_properties.author='' if stage=='review' else '; '.join(m['authors'])
    d.core_properties.last_modified_by='';d.core_properties.title=m['title'];d.core_properties.comments=''
    d.save(out/'manuscript.docx')

def export_template(manuscript,out,template_id,stage='default',submission_id='',compile_pdf=True):
    p=get_template(template_id);m=validate_manuscript(manuscript);out=Path(out).resolve()
    if stage not in {'default','review','final'}:raise ValueError('无效投稿阶段。')
    stage=p['default_stage'] if stage=='default' else stage
    if not isinstance(submission_id,str) or not re.fullmatch(r'[A-Za-z0-9-]{0,32}',submission_id):raise ValueError('投稿编号只接受字母、数字和短横线。')
    if out.exists():raise ValueError('模板输出目录已存在，请使用新目录。')
    out.mkdir(parents=True);original=unpack_original(p,out/'upstream')
    canonical=json.dumps(m,ensure_ascii=False,sort_keys=True,indent=2)
    (out/'manuscript-source.json').write_text(canonical,encoding='utf-8')
    assets={'figure':[],'equation':[]}
    for kind,field in [('figure','path'),('equation','image_path')]:
        for i,item in enumerate(m[kind+'s'],1):
            if not item.get(field):assets[kind].append(None);continue
            src=Path(item[field]);rel=f'figures/{kind}-{i:02d}{src.suffix.lower()}';target=out/rel;target.parent.mkdir(exist_ok=True);shutil.copyfile(src,target);assets[kind].append(rel)
    origin={k:p[k] for k in ('id','venue','year','source_url','asset_sha256','guidelines','format')}
    origin.update(stage=stage,mode='official_docx_copy' if p['format']=='Word' else 'official_class_project_adapter',submission_id=submission_id,
                  canonical_source_sha256=hashlib.sha256(canonical.encode()).hexdigest())
    save(out/'template-origin.json',origin)
    warnings=['请作者确认投稿年份、赛道、语言、页数、引用、身份信息及期刊要求；不是投稿合规认证。']
    if stage=='final' and not m['authors']:warnings.append('作者与单位信息尚未提供。')
    if re.search(r'[\u3400-\u9fff]',canonical):warnings.append('保留中文原稿，启用了中文兼容字体；未自动翻译为英文投稿稿。')
    if p['id']=='cvpr-2026' and stage=='review' and not submission_id:warnings.append('缺真实投稿编号：当前使用00000，提交前必须替换。')
    if p['id']=='neurips-2026':warnings.append('保留官方checklist，尚需作者逐项填写。')
    if p['id']=='icml-2026' and not any('impact' in s['heading'].lower() for s in m['sections']):warnings.append('原稿未提供Impact Statement，未自动编造。')
    if p['id']=='icml-2026' and stage=='final':warnings.append('当前结构化原稿尚无单位和通讯作者字段，署名稿中的占位/缺失提示需要作者补齐。')
    if p['id']=='acl-2026' and not any(re.search('limitation|局限',s['heading'],re.I) for s in m['sections']):warnings.append('原稿未提供Limitations，未自动编造。')
    paths={};compilation={'attempted':False};status='not_requested'
    if p['format']=='Word':
        _word(m,original,out,stage,assets);paths['docx']=str(out/'manuscript.docx')
        with zipfile.ZipFile(original) as a,zipfile.ZipFile(paths['docx']) as b:
            from lxml import etree
            def canonical(data):return etree.tostring(etree.fromstring(data),method='c14n')
            origin['styles_preserved']=canonical(a.read('word/styles.xml'))==canonical(b.read('word/styles.xml'))
            origin['numbering_preserved']=canonical(a.read('word/numbering.xml'))==canonical(b.read('word/numbering.xml'))
        origin['title_frame_adjustment']='Authors use the original Title frame width to flow below variable-length titles.'
        save(out/'template-origin.json',origin)
    else:
        for f in (out/'upstream').rglob('*'):
            if f.is_file() and (f.suffix.lower() in {'.cls','.sty','.bst','.cfg','.clo','.def','.dtx','.ins','.bbx','.cbx'} or f.name=='checklist.tex'):
                target=out/f.name
                if target.exists() and digest(target)!=digest(f):raise ValueError('模板依赖同名冲突：'+f.name)
                if not target.exists():shutil.copyfile(f,target)
        (out/'manuscript.tex').write_text(_tex(m,p,stage,submission_id,assets),encoding='utf-8')
        (out/'references.bib').write_text(_bibtex(m['references']),encoding='utf-8')
        paths={'latex':str(out/'manuscript.tex'),'bibtex':str(out/'references.bib')}
        engine=os.getenv('REPROPROOF_TECTONIC') or shutil.which('tectonic')
        status='source_ready' if engine else 'compiler_missing'
        if compile_pdf and engine:
            env={k:os.environ[k] for k in ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','FONTCONFIG_FILE','FONTCONFIG_PATH') if k in os.environ}
            commands=[];compilation={'engine':'tectonic','attempted':True,'shell_escape_enabled':False,'commands':commands}
            try:
                for ins in ('acmart.ins','elsarticle.ins'):
                    if (out/ins).exists() and not (out/ins.replace('.ins','.cls')).exists():
                        cmd=[engine,'--untrusted','--keep-logs','--keep-intermediates','--outfmt','xdv','--pass','tex','--outdir',str(out),ins];commands.append(cmd)
                        done=subprocess.run(cmd,cwd=out,env=env,capture_output=True,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));(out/(ins+'.log.txt')).write_bytes(done.stdout+done.stderr)
                        if not (out/ins.replace('.ins','.cls')).is_file():raise ValueError('模板文类生成失败，详见安装日志。')
                cmd=[engine,'--untrusted','--keep-logs','--print','--outdir',str(out),'manuscript.tex'];commands.append(cmd)
                from .latex_runner import compile_latex
                compilation['attempts']=compile_latex(cmd,out,env)
                if not (out/'manuscript.pdf').is_file():raise ValueError('编译器未生成PDF。')
                paths['pdf']=str(out/'manuscript.pdf');status='compiled';compilation['pdf_sha256']=digest(out/'manuscript.pdf')
            except (OSError,ValueError,subprocess.TimeoutExpired) as e:
                status='failed';compilation['error']=str(e)
                if isinstance(e,subprocess.TimeoutExpired):
                    (out/'latex-build-0.log').write_bytes((e.stdout or b'')+(e.stderr or b''))
    result={'schema_version':2,'out_dir':str(out),'paths':paths,'template':origin,'compile_status':status,'compilation':compilation,
        'source_sha256':origin['canonical_source_sha256'],'warnings':warnings,'validation':{'content_mapping':'validated structured fields','human_review_required':True,'submission_ready':False}}
    save(out/'export-manifest.json',result)
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,required=True);parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--template',required=True);parser.add_argument('--stage',default='default');parser.add_argument('--submission-id',default='');parser.add_argument('--compile',action='store_true')
    a=parser.parse_args();print(json.dumps(export_template(json.loads(a.input.read_text(encoding='utf-8-sig')),a.out,a.template,a.stage,a.submission_id,a.compile),ensure_ascii=False))
