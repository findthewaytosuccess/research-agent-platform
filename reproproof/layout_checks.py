"""Read-only manuscript checks for a bounded typography repair workflow.

These checks cover declared OOXML, PDF fonts, obvious geometry and pagination.
They are not a vision model or a claim that every aesthetic defect was found.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
import zipfile

from .typography import font_preflight, font_profile

NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
W = '{' + NS['w'] + '}'
MAX_BYTES = 32 * 1024 * 1024


def _json(path):
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('metadata exceeds check budget')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _attr(node, name, default=None):
    return node.get(W + name, default) if node is not None else default


def _truth(value):
    return value not in {'false', '0', 'off'}


def _docx(path, profile, emit):
    with zipfile.ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > 64 * 1024 * 1024:
            raise ValueError('expanded DOCX exceeds check budget')
        document = ET.fromstring(archive.read('word/document.xml'))
        styles_tree = ET.fromstring(archive.read('word/styles.xml'))
    styles = {_attr(s, 'styleId'): s for s in styles_tree.findall('w:style', NS)}
    defaults = styles_tree.find('w:docDefaults/w:rPrDefault/w:rPr', NS)
    default_style = next((_attr(s, 'styleId') for s in styles.values()
                          if _attr(s, 'type') == 'paragraph' and _attr(s, 'default') == '1'), 'Normal')

    def chain(style_id):
        result = []; visited = set()
        while style_id in styles and style_id not in visited:
            visited.add(style_id); style = styles[style_id]; result.append(style)
            style_id = _attr(style.find('w:basedOn', NS), 'val')
        return list(reversed(result))

    def merged_rpr(layers):
        fonts = {}; color = None; bold = False
        for rpr in layers:
            if rpr is None: continue
            f = rpr.find('w:rFonts', NS)
            if f is not None: fonts.update({k.split('}')[-1]: v for k, v in f.attrib.items()})
            c = rpr.find('w:color', NS)
            if c is not None: color = {k.split('}')[-1]: v for k, v in c.attrib.items()}
            b = rpr.find('w:b', NS)
            if b is not None: bold = _truth(_attr(b, 'val', '1'))
        return fonts, color, bold

    checked_runs = 0; cjk_chars = 0; title_found = False
    paragraphs = document.findall('.//w:p', NS)
    for pi, para in enumerate(paragraphs):
        style_id = _attr(para.find('w:pPr/w:pStyle', NS), 'val', default_style)
        heading = style_id.casefold().startswith(('title', 'heading'))
        if style_id.casefold() == 'title' and any((t.text or '').strip() for t in para.findall('.//w:t',NS)):
            title_found = True
        base = [defaults] + [s.find('w:rPr', NS) for s in chain(style_id)]
        for ri, run in enumerate(para.findall('.//w:r', NS)):
            text = ''.join(t.text or '' for t in run.findall('.//w:t', NS))
            if not text.strip(): continue
            checked_runs += 1; cjk_chars += len(re.findall(r'[\u3400-\u9fff]', text))
            rpr = run.find('w:rPr', NS)
            char_style = _attr(rpr.find('w:rStyle', NS), 'val') if rpr is not None else None
            fonts, color, bold = merged_rpr(base + [s.find('w:rPr', NS) for s in chain(char_style)] + [rpr])
            where = f'paragraph {pi + 1}, run {ri + 1}'
            if any('theme' in k.casefold() for k in fonts):
                emit('docx_theme_font', 'error', '有效文字格式仍含主题字体覆盖。', True, where)
            expected_cjk = profile['heading_cjk' if heading else 'body_cjk']
            if bold and not heading and profile['id'] == 'windows-classic':
                expected_cjk = profile['heading_cjk']
            expected_latin = profile['heading_latin' if heading else 'body_latin']
            if fonts.get('eastAsia') != expected_cjk or any(fonts.get(k) != expected_latin for k in ('ascii', 'hAnsi', 'cs')):
                emit('docx_font_roles', 'error', '中西文字体与所选方案不一致。', True, where)
            if color is None or color.get('val', '').upper() != '000000' or any('theme' in k.lower() for k in color):
                emit('docx_text_color', 'error', '文字没有显式使用纯黑，或仍被主题颜色控制。', True, where)
            if profile.get('heading_bold') is False and bold and re.search(r'[\u3400-\u9fff]', text):
                emit('docx_synthetic_bold', 'error', '宋体方案出现未约定的中文加粗。', True, where)

    if not checked_runs:emit('docx_empty','error','Word 文稿没有可检查的正文文字。',True)
    if not title_found:emit('docx_title_missing','error','Word 文稿缺少使用 Title 样式的非空标题。',True)

    tables = document.findall('.//w:tbl', NS); cell_count = 0
    for ti, table in enumerate(tables):
        where = f'table {ti + 1}'
        props = table.find('w:tblPr', NS); borders = props.find('w:tblBorders', NS) if props is not None else None
        for edge in ('top', 'bottom'):
            border = borders.find('w:' + edge, NS) if borders is not None else None
            if _attr(border, 'val') != 'single' or _attr(border, 'sz') != '8' or _attr(border, 'color', '').upper() != '000000':
                emit('table_outer_rules', 'error', '表格顶线或底线不是纯黑 1pt 实线。', True, where)
        for edge in ('left', 'right', 'insideH', 'insideV', 'start', 'end'):
            border = borders.find('w:' + edge, NS) if borders is not None else None
            if _attr(border, 'val') not in {'nil', 'none'}:
                emit('table_extra_rules', 'error', '表格含竖线或内部数据行边线。', True, where)
        for row_index, row in enumerate(table.findall('w:tr', NS)):
            for ci, cell in enumerate(row.findall('w:tc', NS)):
                cell_count += 1; location = f'{where}, row {row_index + 1}, cell {ci + 1}'
                cp = cell.find('w:tcPr', NS)
                shade = cp.find('w:shd', NS) if cp is not None else None
                if _attr(shade, 'fill', '').upper() != 'FFFFFF' or _attr(shade, 'val') not in {'clear', 'nil'} or any('theme' in k.lower() for k in (shade.attrib if shade is not None else {})):
                    emit('table_background', 'error', '表格单元格并非明确的纯白背景。', True, location)
                if _attr(cp.find('w:vAlign', NS) if cp is not None else None, 'val') != 'center':
                    emit('table_vertical_alignment', 'error', '表格单元格没有垂直居中。', True, location)
                for para in cell.findall('w:p', NS):
                    if _attr(para.find('w:pPr/w:jc', NS), 'val') != 'center':
                        emit('table_horizontal_alignment', 'error', '表格段落没有水平居中。', True, location)
                    spacing = para.find('w:pPr/w:spacing', NS)
                    if _attr(spacing, 'before', '0') != _attr(spacing, 'after', '0'):
                        emit('table_asymmetric_spacing', 'error', '单元格段前后距离不对称，可能破坏视觉居中。', True, location)
                cell_borders = cp.find('w:tcBorders', NS) if cp is not None else None
                if row_index == 0:
                    rule = cell_borders.find('w:bottom', NS) if cell_borders is not None else None
                    if _attr(rule, 'val') != 'single' or _attr(rule, 'sz') != '4' or _attr(rule, 'color', '').upper() != '000000':
                        emit('table_header_rule', 'error', '表头下线不是纯黑 0.5pt 实线。', True, location)
                for border in list(cell_borders) if cell_borders is not None else []:
                    if row_index == 0 and border.tag == W + 'bottom': continue
                    if _attr(border, 'val') not in {'nil', 'none'}:
                        emit('table_extra_rules', 'error', '单元格存在额外边线。', True, location)
    return {'text_runs': checked_runs, 'cjk_characters': cjk_chars, 'tables': len(tables), 'cells': cell_count}


def _pdf_geometry(path, emit, label):
    from pypdf import PdfReader
    from pypdf.generic import ContentStream
    reader = PdfReader(path); pages = []; tolerance = 24
    for number, page in enumerate(reader.pages, 1):
        box = page.mediabox; left, bottom, right, top = map(float, (box.left, box.bottom, box.right, box.top))
        origins = []
        def text_visit(text, cm, tm, font, size):
            if not text.strip(): return
            x = float(tm[4])*float(cm[0])+float(tm[5])*float(cm[2])+float(cm[4])
            y = float(tm[4])*float(cm[1])+float(tm[5])*float(cm[3])+float(cm[5])
            origins.append((x, y))
        text = page.extract_text(visitor_text=text_visit) or ''
        bad = [(round(x, 2), round(y, 2)) for x, y in origins
               if x < left-tolerance or x > right+tolerance or y < bottom-tolerance or y > top+tolerance]
        if bad:
            emit('pdf_text_outside_page', 'error', 'PDF 文字基线明显位于页面边界外。', True, f'{label}, page {number}', details={'origins': bad[:8], 'tolerance_pt': tolerance})
        # Check top-level raster images using their unit-square CTM. Nested
        # forms, clipping paths and exact glyph bounding boxes need human/VLM review.
        ctm = [1., 0., 0., 1., 0., 0.]; stack = []; images = 0
        resources = page.get('/Resources'); resources = resources.get_object() if resources else {}
        objects = resources.get('/XObject'); objects = objects.get_object() if objects else {}
        for args, op in ContentStream(page.get_contents(), reader).operations:
            if op == b'q': stack.append(ctm[:])
            elif op == b'Q': ctm = stack.pop() if stack else [1.,0.,0.,1.,0.,0.]
            elif op == b'cm':
                a,b,c,d,e,f = map(float,args); A,B,C,D,E,F = ctm
                ctm=[a*A+b*C,a*B+b*D,c*A+d*C,c*B+d*D,e*A+f*C+E,e*B+f*D+F]
            elif op == b'Do' and args[0] in objects and objects[args[0]].get_object().get('/Subtype') == '/Image':
                images += 1; a,b,c,d,e,f = ctm
                corners=[(e,f),(a+e,b+f),(c+e,d+f),(a+c+e,b+d+f)]
                if any(x < left-tolerance or x > right+tolerance or y < bottom-tolerance or y > top+tolerance for x,y in corners):
                    emit('pdf_image_outside_page', 'error', 'PDF 图像范围明显超出页面。', True, f'{label}, page {number}')
        pages.append({'page':number,'text_characters':len(text.strip()),'text_origin_count':len(origins),'checked_top_level_images':images,'text':text})
    if len(pages)>1:
        tail=pages[-1]['text'].strip()
        if re.match(r'^(?:\d+\s*)?(?:参考文献|References|Bibliography)(?:\s|$)',tail,re.I) and len(tail)<800:
            emit('reference_only_last_page', 'error', '最后一页仅有少量参考文献，可先尝试缩小插图后重新排版。', True, label)
    for page in pages:page.pop('text')
    return {'pages':pages,'bounds_tolerance_pt':tolerance,'scope':'text origins and top-level raster image bounds; not exact glyph, overlap or nested-form analysis'}


def _normalized_font(value):
    value = re.sub(r'^/?[A-Z]{6}\+', '', value)
    return re.sub(r'[^a-z0-9]', '', value.lower())


def check_manuscript(export_dir, rendered_pdf=None, profile_name='simsun-three-line'):
    directory=Path(export_dir).resolve(); profile=font_profile(profile_name)
    findings=[]; seen=set(); checks={}; hashes={}
    def emit(code,severity,message,repairable,location=None,details=None):
        key=(code,location)
        if key in seen or len(findings)>=500:return
        seen.add(key);findings.append({'code':code,'severity':severity,'message':message,'repairable':repairable,
                                      **({'location':location} if location else {}),**({'details':details} if details else {})})
    manifest={};source={}
    try:
        if (directory/'export-manifest.json').is_file():manifest=_json(directory/'export-manifest.json')
        if (directory/'manuscript-source.json').is_file():source=_json(directory/'manuscript-source.json')
    except (OSError,ValueError) as exc:emit('invalid_export_metadata','blocked','导出元数据不可读取：'+type(exc).__name__,False)
    if not isinstance(manifest,dict) or not isinstance(manifest.get('paths',{}),dict):
        emit('invalid_export_metadata','blocked','导出清单需要对象类型的路径记录。',False);manifest={}
    if not isinstance(source,dict):
        emit('invalid_export_metadata','blocked','文稿快照不是结构化对象。',False);source={}
    paths=manifest.get('paths',{}) if isinstance(manifest,dict) else {}
    want_docx=not paths or 'docx' in paths;want_latex=not paths or 'latex' in paths or 'pdf' in paths
    preflight=font_preflight(profile,source.get('language','zh'));checks['font_preflight']=preflight
    if preflight['missing']:emit('fonts_missing','blocked','所选字体在当前运行环境不可用。',False,details={'missing':preflight['missing']})
    expected=[('docx',directory/'manuscript.docx')] if want_docx else []
    if want_latex:expected.append(('latex_pdf',directory/'manuscript.pdf'))
    if want_docx:
        if rendered_pdf is None:emit('word_preview_missing','blocked','Word 尚无实际渲染预览，不能宣称版式检查通过。',False)
        else:expected.append(('word_pdf',Path(rendered_pdf).resolve()))
    for kind,path in expected:
        if not path.is_file():
            emit('artifact_missing','blocked','缺少需要检查的实际产物。',False,kind);continue
        if path.stat().st_size>MAX_BYTES:
            emit('artifact_too_large','blocked','产物超过检查预算。',False,kind);continue
        hashes[kind]=hashlib.sha256(path.read_bytes()).hexdigest()
        try:
            if kind=='docx':checks[kind]=_docx(path,profile,emit)
            else:
                from scripts.audit_paper_fonts import audit_pdf
                info=audit_pdf(path);checks[kind]={'fonts':info,'geometry':_pdf_geometry(path,emit,kind)}
                if not info['all_fonts_embedded']:emit('pdf_font_not_embedded','error','PDF 存在未嵌入字体或没有可验证的字体。',True,kind)
                allowed=[_normalized_font(profile[k]) for k in ('body_cjk','heading_cjk','body_latin','heading_latin')]
                if source.get('equations'):allowed += ['cm','lm','stix','cambriamath','symbol']
                unexpected=[f['name'] for f in info['fonts'] if not any(_normalized_font(f['name']).startswith(a) for a in allowed)]
                if unexpected:emit('pdf_font_substitution','error','PDF 实际字体不属于所选方案。',True,kind,{'fonts':unexpected})
                if re.search(r'[\u3400-\u9fff]',json.dumps(source,ensure_ascii=False)) and not info['extractable_cjk_characters']:
                    emit('pdf_cjk_text_not_extractable','warning' if kind=='word_pdf' else 'error',
                         'PDF 无可提取中文；文字可能被转为图形，需检查可检索性。',False,kind)
        except Exception as exc:
            emit('check_unavailable','blocked','无法完成该产物检查：'+type(exc).__name__,False,kind)
    if want_latex:
        log=directory/'manuscript.log'
        if not log.is_file():emit('latex_log_missing','blocked','缺少实际 LaTeX 编译日志。',False)
        else:
            warnings=[line for line in log.read_text(encoding='utf-8',errors='replace').splitlines()
                      if re.search(r'Missing character|Font Warning|font shapes.*not available|font.*substitut',line,re.I)]
            checks['latex_font_warnings']=warnings
            if warnings:emit('latex_font_warning','error','LaTeX 编译报告字体缺失或替换。',True,details={'warnings':warnings[:12]})
    errors=[f for f in findings if f['severity']=='error'];blocked=[f for f in findings if f['severity']=='blocked']
    actions=[]
    if any(f['repairable'] and f['code']!='reference_only_last_page' for f in errors):
        actions.append({'tool':'reexport','reason_codes':sorted({f['code'] for f in errors if f['repairable'] and f['code']!='reference_only_last_page'}),'font_profile':profile_name})
    if any(f['code']=='reference_only_last_page' for f in errors):
        actions.append({'tool':'fit_figures','reason_codes':['reference_only_last_page'],'max_height_factor':0.85,'minimum_height_inches':1.5})
    return {'schema_version':1,'status':'blocked' if blocked else 'failed' if errors else 'passed',
            'scope':'machine_typography_checks','export_dir':str(directory),'profile':profile,
            'findings':findings,'checks':checks,'repair_actions':actions,'artifact_sha256':hashes,
            'visual_review':{'mode':'deterministic_geometry','human_review_required':True,
                             'limitations':['不判断美观、语义和科研正确性','不能证明无文字重叠、表格截断或所有缺字','只检查文字基线与顶层位图明显出页；最终逐页视觉审核仍有价值']}}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--exports',required=True,type=Path)
    parser.add_argument('--word-pdf',type=Path);parser.add_argument('--profile',default='simsun-three-line')
    parser.add_argument('--out',required=True,type=Path);args=parser.parse_args()
    result=check_manuscript(args.exports,args.word_pdf,args.profile)
    args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'status':result['status'],'report':str(args.out.resolve()),'repair_actions':result['repair_actions']},ensure_ascii=False))
    return 0 if result['status']=='passed' else 2 if result['status']=='blocked' else 1


if __name__=='__main__':raise SystemExit(main())
