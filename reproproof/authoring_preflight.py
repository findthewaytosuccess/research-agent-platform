"""Read-only capability checks before remote drafting incurs model calls."""
import os
from pathlib import Path
import shutil
from .authoring_runtime import runtime_paths,ROOT

def preflight(template_id=None,formats=('latex','docx'),compile_pdf=True):
    paths=runtime_paths();required={};notes=[]
    if template_id:
        from .template_registry import get_template
        profile=get_template(template_id)
        formats=profile['supported_formats']
        required['document_python']=paths.get('docx_python')
    if 'docx' in formats:
        required['document_python']=paths.get('docx_python')
        if compile_pdf:
            required.update(renderer=paths.get('render_docx'),office_python=paths.get('office_python'),poppler=paths.get('poppler'))
            notes.append('Word installation/license is confirmed only by the actual render; paths alone do not certify it.')
    if 'latex' in formats and compile_pdf:
        configured=os.getenv('REPROPROOF_TECTONIC')
        portable=ROOT/'.tools/tectonic/tectonic.exe'
        engine=configured or (str(portable) if portable.is_file() else shutil.which('tectonic'))
        if not template_id:engine=engine or shutil.which('xelatex')
        required['latex_compiler']=engine
        notes.append('TeX cache/network readiness is checked during compilation; only cache-download timeouts receive one bounded retry.')
    missing=[k for k,p in required.items() if not p or not Path(p).exists()]
    return {'status':'blocked' if missing else 'ready','missing':missing,'resolved_paths':required,'notes':notes,
        'next_action':'configure_missing_runtime_then_resume' if missing else 'verify_evidence_then_generate',
        'model_calls':0}
