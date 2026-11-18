"""Compile with one bounded retry only when a timed-out TeX run fetched dependencies."""
from pathlib import Path
import subprocess
from .authoring_loop import save

def compile_latex(command,out,env):
    out=Path(out);attempts=[]
    for index,timeout in enumerate((120,180)):
        try:
            p=subprocess.run(command,cwd=out,env=env,capture_output=True,timeout=timeout,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            data=p.stdout+p.stderr
            status='compiled' if p.returncode==0 else 'failed'
            row={'attempt':index+1,'timeout_seconds':timeout,'exit_code':p.returncode,'status':status,'next_action':'verify_pdf' if p.returncode==0 else 'inspect_compiler_error'}
        except subprocess.TimeoutExpired as exc:
            data=(exc.stdout or b'')+(exc.stderr or b'')
            downloading=b'downloading' in data.lower()
            row={'attempt':index+1,'timeout_seconds':timeout,'exit_code':None,'status':'timeout',
                'next_action':'retry_with_warmed_cache' if downloading and index==0 else 'report_timeout_blocker'}
        (out/f'latex-attempt-{index+1}.log').write_bytes(data)
        (out/'latex-build-0.log').write_bytes(data)
        attempts.append(row);save(out/'compile-recovery.json',{'attempts':attempts,'max_attempts':2})
        if row['status']=='compiled':return attempts
        if row['next_action']!='retry_with_warmed_cache':raise ValueError('LaTeX compilation '+row['status']+'; see compile-recovery.json and attempt logs.')
    raise ValueError('LaTeX recovery budget exhausted.')
