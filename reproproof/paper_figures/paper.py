"""Measure real LaTeX dimensions and compile the figure with its caption/reference."""
import json
import os
from pathlib import Path
import re
import shutil
import unicodedata
from .contracts import FigureFailure,save,digest

def _engine():
    from ..authoring_runtime import ROOT
    engine=os.getenv('REPROPROOF_TECTONIC') or str(ROOT/'.tools/tectonic/tectonic.exe')
    if not Path(engine).is_file():engine=shutil.which('tectonic')
    if not engine:raise FigureFailure('template_unavailable','Tectonic compiler is not available.')
    return engine

def _compile(folder,task,cancel_event):
    from .runner import execute
    engine=_engine();folder=Path(folder)
    for stem in ('acmart','elsarticle'):
        if (folder/(stem+'.ins')).exists() and not (folder/(stem+'.cls')).exists():
            execute([engine,'--untrusted','--keep-intermediates','--outfmt','xdv','--pass','tex',stem+'.ins'],folder,task,'docstrip',120,cancel_event)
    execute([engine,'--untrusted','--keep-logs','--print','manuscript.tex'],folder,task,'latex',180,cancel_event)
    if not (folder/'manuscript.pdf').exists():raise FigureFailure('template_failed','Compiler produced no PDF.')

def measure_template(spec,candidate,task,cancel_event):
    from ..template_export import export_template
    from ..template_registry import get_template
    profile=get_template(spec['id'])
    if profile['format']!='LaTeX':raise FigureFailure('template_unavailable','Paper-layout verification currently requires an actual LaTeX template.')
    if spec.get('width','column') not in {'column','text'}:raise FigureFailure('invalid_spec','Template width must be column or text.')
    folder=Path(candidate)/'template-probe'
    manuscript={'title':'Figure layout verification','authors':[],'language':'en','abstract':'A deterministic layout check.',
        'sections':[{'heading':'Layout measurement','paragraphs':['This document measures the active template dimensions.']}], 'tables':[],'figures':[],'references':[]}
    result=export_template(manuscript,folder,spec['id'],stage='final',compile_pdf=False)
    tex=(folder/'manuscript.tex').read_text(encoding='utf-8').replace(r'\end{document}',r'\typeout{RP-COLUMNWIDTH=\the\columnwidth}\typeout{RP-TEXTWIDTH=\the\textwidth}'+'\n'+r'\end{document}')
    (folder/'manuscript.tex').write_text(tex,encoding='utf-8');_compile(folder,task,cancel_event)
    log=(folder/'latex.stdout.log').read_text(encoding='utf-8',errors='replace')+(folder/'manuscript.log').read_text(encoding='utf-8',errors='replace')
    column=re.search(r'RP-COLUMNWIDTH=([0-9.]+)pt',log);text=re.search(r'RP-TEXTWIDTH=([0-9.]+)pt',log)
    if not column or not text:raise FigureFailure('template_failed','Actual template dimensions were not emitted.')
    width=float((column if spec.get('width','column')=='column' else text)[1])/72.27
    result={'template_id':spec['id'],'template_sha256':profile['asset_sha256'],'columnwidth_pt':float(column[1]),'textwidth_pt':float(text[1]),
        'width_inches':width,'selected_width':spec.get('width','column'),'measurement':'actual_TeX_typeout','probe_dir':str(folder)}
    save(Path(candidate)/'template-dimensions.json',result);return result

def compile_page(spec,candidate,task,caption,cancel_event):
    from ..manuscript_export import latex_escape
    from ..authoring_runtime import runtime_paths
    from ..template_export import _header
    from ..template_registry import get_template
    from .. import template_export
    from scripts.audit_paper_fonts import audit_pdf
    from pypdf import PdfReader
    from .runner import execute
    candidate=Path(candidate);folder=candidate/'template-probe';profile=get_template(spec['id'])
    m={'title':'Paper Figure Layout Check','authors':[],'abstract':'The figure is placed at the measured publication width.'}
    header,_=_header(profile,'final',m,'');wide=spec.get('width','column')=='text';env='figure*' if wide else 'figure'
    body=(r'\section{Figure and claim check}'+'\n'+latex_escape(caption.get('body_reference') or 'The following figure is scoped to the provided data and recorded analysis.')+
        r' See Figure~\ref{fig:checked}.'+'\n'+r'\begin{'+env+r'}[htbp]\centering'+'\n'+(r'\includegraphics[width=\textwidth]{plot.pdf}' if wide else r'\includegraphics[width=\columnwidth]{plot.pdf}')+'\n'+
        r'\caption{'+latex_escape(caption['text'])+r'}\label{fig:checked}'+'\n'+r'\end{'+env+'}\n'+r'\end{document}')
    shutil.copyfile(candidate/'figure.pdf',folder/'plot.pdf');(folder/'manuscript.tex').write_text(header+body,encoding='utf-8')
    _compile(folder,task,cancel_event);shutil.copyfile(folder/'manuscript.pdf',candidate/'paper.pdf')
    log=(folder/'manuscript.log').read_text(encoding='utf-8',errors='replace');issues=[]
    for pattern in ['Overfull','Missing character','undefined references','Font Warning']:
        if pattern in log:issues.append(pattern)
    text='\n'.join(p.extract_text() or '' for p in PdfReader(candidate/'paper.pdf').pages)
    if 'Figure' not in text or '??' in text:issues.append('figure_reference_unresolved')
    def words(value):return ''.join(c for c in unicodedata.normalize('NFKC',value) if c.isalnum()).lower()
    if words(caption['text']) not in words(text):issues.append('caption_text_missing_in_compiled_pdf')
    if caption.get('body_reference') and words(caption['body_reference']) not in words(text):issues.append('body_reference_missing_in_compiled_pdf')
    dimensions=json.loads((candidate/'template-dimensions.json').read_text(encoding='utf-8'))
    scene=json.loads((candidate/'render-manifest.json').read_text(encoding='utf-8'))
    source_width=float(PdfReader(candidate/'figure.pdf').pages[0].mediabox.width)
    scale=dimensions['width_inches']*72/source_width
    effective_font=scene['style']['font_size']*scale
    if effective_font<6:issues.append('figure_font_below_6pt_at_publication_width')
    fonts=audit_pdf(candidate/'paper.pdf')
    if not fonts['all_fonts_embedded']:issues.append('unembedded_font')
    runtime=runtime_paths();poppler=Path(runtime.get('poppler') or '')/'pdftoppm.exe'
    if not poppler.is_file():
        found=shutil.which('pdftoppm');poppler=Path(found) if found else None
    if poppler:
        execute([str(poppler),'-png','-scale-to','1400',str(candidate/'paper.pdf'),str(candidate/'paper-page')],candidate,task,'paper-render',45,cancel_event)
    else:issues.append('page_preview_renderer_unavailable')
    return {'status':'passed' if not issues else 'needs_review','issues':issues,'pages':len(PdfReader(candidate/'paper.pdf').pages),
        'fonts':fonts,'actual_dimensions':dimensions,'figure_pdf_width_pt':source_width,'insertion_scale':scale,'effective_figure_font_size_pt':effective_font,
        'caption_and_body_extracted_from_pdf':not any('missing_in_compiled_pdf' in v for v in issues),
        'caption_sha256':digest(candidate/'caption.txt'),'figure_reference':'fig:checked','compiled':True,
        'scope':'real_template_compile_dimensions_fonts_reference_and_log','human_visual_review_required':True}
