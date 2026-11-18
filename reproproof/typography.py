"""Shared, explicit manuscript font profiles and local font preflight."""
import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

PROFILES = {
    'simsun-three-line': {'body_cjk':'SimSun','heading_cjk':'SimSun',
                         'body_latin':'Times New Roman','heading_latin':'Times New Roman',
                         'cjk_bold':'SimSun','heading_cjk_bold':'SimSun','heading_bold':False},
    'academic-noto': {'body_cjk':'Noto Serif CJK SC','heading_cjk':'Noto Sans CJK SC',
                     'body_latin':'Times New Roman','heading_latin':'Arial',
                     'cjk_bold':'Noto Serif CJK SC Bold'},
    'windows-classic': {'body_cjk':'SimSun','heading_cjk':'Microsoft YaHei',
                       'body_latin':'Times New Roman','heading_latin':'Arial',
                       'cjk_bold':'Microsoft YaHei Bold'},
}
FILES = {'Noto Serif CJK SC':'NotoSerifCJKsc-Regular.otf','Noto Serif CJK SC Bold':'NotoSerifCJKsc-Bold.otf',
         'Noto Sans CJK SC':'NotoSansCJKsc-Regular.otf','Noto Sans CJK SC Bold':'NotoSansCJKsc-Bold.otf',
         'SimSun':'simsun.ttc','Microsoft YaHei':'msyh.ttc','Microsoft YaHei Bold':'msyhbd.ttc',
         'Times New Roman':'times.ttf','Times New Roman Bold':'timesbd.ttf',
         'Times New Roman Italic':'timesi.ttf','Times New Roman Bold Italic':'timesbi.ttf',
         'Arial':'arial.ttf','Arial Bold':'arialbd.ttf'}


def font_profile(name=None):
    name=name or os.getenv('REPROPROOF_FONT_PROFILE','simsun-three-line')
    if name not in PROFILES:raise ValueError('Unknown manuscript font profile: '+str(name))
    return {'id':name,**PROFILES[name],'body_pt':11,'title_pt':20,'heading_pt':14,'caption_pt':10,
            'layout_version':2,'text_color':'000000','table_style':'three-line'}



def _fontconfig_fonts(names):
    """Match installed faces by full family and style; fontconfig aliases are not proof."""
    names = list(dict.fromkeys(names))
    found = dict.fromkeys(names)
    binary = shutil.which("fc-list")
    if not binary:
        return found
    try:
        output = subprocess.run([binary, "--format", "%{family}|%{style}|%{file}\\n"],
                                capture_output=True, timeout=8, check=True)
        lines = output.stdout.decode("utf-8", errors="replace").splitlines()
    except (OSError, subprocess.SubprocessError):
        return found
    faces = {}
    for line in lines:
        fields = line.split("|", 2)
        if len(fields) != 3 or not Path(fields[2]).is_file():
            continue
        family, style, path = fields
        for alias in family.split(","):
            for variant in style.split(","):
                descriptor = variant.strip().casefold()
                if descriptor in {"regular", "normal", "book", "roman"}:
                    descriptor = ""
                name = (alias.strip().casefold() + " " + descriptor).strip()
                faces.setdefault(name, path)
    return {name: faces.get(name.casefold()) for name in names}

def font_preflight(profile=None,language='zh'):
    p=profile or font_profile()
    names=[p['body_latin'],p['body_latin']+' Bold',p['body_latin']+' Italic',p['body_latin']+' Bold Italic',p['heading_latin'],p['heading_latin']+' Bold']
    if language=='zh':names += [p['body_cjk'],p['cjk_bold'],p['heading_cjk'],p.get('heading_cjk_bold',p['heading_cjk']+' Bold')]
    roots=[Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts',Path(os.environ.get('LOCALAPPDATA',''))/'Microsoft/Windows/Fonts']
    # A file in the project cache is not proof of registration for Word.
    registered={}
    if os.name=='nt':
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive,r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts') as key:
                    for i in range(winreg.QueryInfoKey(key)[1]):
                        _,value,_=winreg.EnumValue(key,i)
                        if isinstance(value,str):
                            path=Path(value)
                            candidates=[path] if path.is_absolute() else [r/path for r in roots]
                            for candidate in candidates:
                                if candidate.is_file():registered[candidate.name.casefold()]=str(candidate)
            except OSError:pass
    found=({name:registered.get(FILES.get(name,'').casefold()) for name in dict.fromkeys(names)}
           if os.name == 'nt' else _fontconfig_fonts(names))
    return {'profile':p,'status':'ready' if all(found.values()) else 'fonts_missing',
            'fonts':found,'missing':[n for n,path in found.items() if not path],
            'method':'Windows registered font files' if os.name=='nt' else 'fontconfig exact family and style',
            'docx_fonts_embedded':False,'pdf_embedding_requires_post_compile_check':True}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--profile',choices=PROFILES,default=None)
    args=parser.parse_args();print(json.dumps(font_preflight(font_profile(args.profile)),ensure_ascii=False,indent=2))
