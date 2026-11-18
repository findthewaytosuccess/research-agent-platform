"""Deterministic manuscript export; prose cannot become executable LaTeX.

DOCX creation requires python-docx and must be followed by render/visual QA.
The application invokes DOCX export with its configured document runtime.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import os
import sys
from urllib.parse import urlsplit


MAX_TEXT = 500_000
MAX_FIGURE_BYTES = 20 * 1024 * 1024
REF_ID = re.compile(r"[A-Za-z][A-Za-z0-9:_-]{0,95}\Z")
CITATION = re.compile(r"\[([A-Za-z][A-Za-z0-9:_-]{0,95}(?:,\s*[A-Za-z][A-Za-z0-9:_-]{0,95})*)\]")
MATH_COMMANDS = {"frac", "sqrt", "sum", "prod", "min", "max", "log", "ln", "exp", "sin", "cos",
                 "left", "right", "cdot", "times", "le", "leq", "ge", "geq", "neq", "in", "notin",
                 "mathbb", "mathbf", "mathrm", "mathcal", "text", "operatorname", "overline", "hat",
                 "bar", "tilde", "vec", "partial", "nabla", "infty", "alpha", "beta", "gamma",
                 "delta", "epsilon", "varepsilon", "eta", "theta", "lambda", "mu", "nu", "pi",
                 "rho", "sigma", "tau", "phi", "psi", "omega", "Gamma", "Delta", "Sigma", "Pi",
                 "Theta", "Lambda", "Omega", "quad", "qquad", "pm", "mp", "int", "lim"}


class ExportError(ValueError):
    pass


def _text(value, name, maximum=20000, empty=False):
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value or (not empty and not value.strip()):
        raise ExportError(name + " must be bounded text")
    return value.strip()


def _list(value, name, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ExportError(name + " must be a bounded array")
    return value


def _figure(path):
    if not isinstance(path, str):
        raise ExportError("figure path must be a string")
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.stat().st_size > MAX_FIGURE_BYTES or path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".pdf"}:
        raise ExportError("figures require a PNG/JPEG/PDF file within 20 MiB")
    prefix = path.read_bytes()[:8]
    if not (prefix.startswith(b"\x89PNG\r\n\x1a\n") or prefix.startswith(b"\xff\xd8") or prefix.startswith(b"%PDF")):
        raise ExportError("figure content is not a supported image/PDF")
    return str(path)


def _safe_math(value):
    value = _text(value, "equation latex", 2000)
    if any(c in value for c in ("%", "#", "&", "$", "\x00")):
        raise ExportError("equation contains unsupported TeX control characters")
    commands = re.findall(r"\\([A-Za-z]+)", value)
    if set(commands) - MATH_COMMANDS:
        raise ExportError("equation contains a non-mathematical or unsupported TeX command")
    if re.search(r"\\[^A-Za-z{} ,!;:]", value):
        raise ExportError("equation contains an unsupported control symbol")
    depth = 0
    for char in re.sub(r"\\[{}]", "", value):
        depth += (char == "{") - (char == "}")
        if depth < 0: raise ExportError("unbalanced equation braces")
    if depth:
        raise ExportError("unbalanced equation braces")
    return value


def validate_manuscript(manuscript):
    allowed = {"title", "authors", "abstract", "sections", "references", "tables", "figures", "equations", "language"}
    if not isinstance(manuscript, dict) or set(manuscript) - allowed:
        raise ExportError("unsupported manuscript fields")
    value = {"title": _text(manuscript.get("title"), "title", 300),
             "abstract": _text(manuscript.get("abstract", ""), "abstract", 12000, empty=True),
             "authors": [_text(a, "author", 200) for a in _list(manuscript.get("authors", []), "authors", 30)],
             "sections": [], "references": [], "tables": [], "figures": [], "equations": []}
    language = manuscript.get("language") or ("zh" if re.search(r"[\u3400-\u9fff]", value["title"] + value["abstract"]) else "en")
    if language not in {"zh", "en"}: raise ExportError("language must be zh or en")
    value["language"] = language
    for section in _list(manuscript.get("sections", []), "sections", 30):
        if not isinstance(section, dict) or set(section) != {"heading", "paragraphs"}:
            raise ExportError("sections require heading and paragraphs")
        value["sections"].append({"heading": _text(section["heading"], "heading", 250),
            "paragraphs": [_text(p, "paragraph", 20000) for p in _list(section["paragraphs"], "paragraphs", 100)]})
    ids = set()
    for ref in _list(manuscript.get("references", []), "references", 200):
        if not isinstance(ref, dict) or set(ref) - {"id", "title", "authors", "year", "doi", "url"}:
            raise ExportError("invalid reference fields")
        rid = ref.get("id")
        if not isinstance(rid, str) or not REF_ID.fullmatch(rid) or rid in ids:
            raise ExportError("reference ids must be unique safe citation identifiers")
        ids.add(rid)
        year = ref.get("year")
        if year is not None and (type(year) is not int or not 1000 <= year <= 2200):
            raise ExportError("reference year must be an integer or null")
        doi, url = ref.get("doi"), ref.get("url")
        if doi and (not isinstance(doi, str) or not re.fullmatch(r"10\.[0-9]{4,9}/[^\s<>\\{}]+", doi)):
            raise ExportError("invalid reference DOI")
        if url:
            url = _text(url, "reference URL", 2000)
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or any(c in url for c in "\\{}\r\n"):
                raise ExportError("reference URL must be HTTP(S), without credentials or TeX controls")
        value["references"].append({"id": rid, "title": _text(ref.get("title"), "reference title", 1500),
            "authors": [_text(a, "reference author", 200) for a in _list(ref.get("authors", []), "reference authors", 100)],
            "year": year, "doi": doi or None, "url": url or None})
    for table in _list(manuscript.get("tables", []), "tables", 20):
        if not isinstance(table, dict) or set(table) - {"caption", "headers", "rows", "section"}:
            raise ExportError("invalid table fields")
        headers = [_text(h, "column heading", 200) for h in _list(table.get("headers"), "headers", 8)]
        if not headers: raise ExportError("table needs at least one column")
        rows = []
        for row in _list(table.get("rows"), "rows", 200):
            if not isinstance(row, list) or len(row) != len(headers): raise ExportError("table row width differs from headings")
            cells = []
            for cell in row:
                if cell is None: cells.append("")
                elif type(cell) in (int, float) and (type(cell) is int or math.isfinite(cell)): cells.append(str(cell))
                else: cells.append(_text(cell, "table cell", 3000, empty=True))
            rows.append(cells)
        value["tables"].append({"caption": _text(table.get("caption"), "table caption", 1500),
            "headers": headers, "rows": rows, "section": table.get("section")})
    for figure in _list(manuscript.get("figures", []), "figures", 15):
        if not isinstance(figure, dict) or set(figure) - {"path", "caption", "section", "max_height_inches"}:
            raise ExportError("invalid figure fields")
        max_height=figure.get("max_height_inches",3.15)
        if type(max_height) not in (int,float) or not math.isfinite(max_height) or not 1 <= max_height <= 4.8:
            raise ExportError("figure max_height_inches must be a finite number in [1,4.8]")
        value["figures"].append({"path": _figure(figure.get("path")),
            "caption": _text(figure.get("caption"), "figure caption", 2000), "section": figure.get("section"),
            "max_height_inches":float(max_height)})
    for equation in _list(manuscript.get("equations", []), "equations", 30):
        if not isinstance(equation, dict) or set(equation) - {"latex", "image_path", "caption", "section"}:
            raise ExportError("equations require restricted latex and an optional rendered image_path")
        image_path = _figure(equation["image_path"]) if equation.get("image_path") else None
        if image_path and Path(image_path).suffix.lower() == ".pdf": raise ExportError("equation Word image must be PNG/JPEG")
        value["equations"].append({"latex": _safe_math(equation.get("latex")), "image_path": image_path,
            "caption": _text(equation.get("caption", ""), "equation caption", 1000, empty=True), "section": equation.get("section")})
    headings = {s["heading"] for s in value["sections"]}
    if len(headings) != len(value["sections"]):
        raise ExportError("section headings must be unique for unambiguous asset placement")
    for kind in ("tables", "figures", "equations"):
        for item in value[kind]:
            if item.get("section") is not None and (not isinstance(item["section"],str) or item["section"] not in headings):
                raise ExportError("asset section must name an existing section heading")
        # This is a stable sort: assets in one section retain their input order.
        # Both formats then enumerate the same canonical order, and the source
        # snapshot/hash describes the order actually presented to the reader.
        order={section["heading"]:index for index,section in enumerate(value["sections"])}
        value[kind].sort(key=lambda item:order.get(_asset_location(value,item),len(order)))
    text = json.dumps(value, ensure_ascii=False, allow_nan=False)
    if len(text.encode()) > MAX_TEXT: raise ExportError("manuscript exceeds 500 KB")
    used = set()
    prose = [value["title"], value["abstract"], *[p for s in value["sections"] for p in s["paragraphs"]],
             *[s["heading"] for s in value["sections"]], *[v["caption"] for k in ("tables", "figures", "equations") for v in value[k]]]
    for paragraph in prose:
        for match in CITATION.finditer(paragraph):
            used.update(part.strip() for part in match.group(1).split(","))
    if used - ids: raise ExportError("manuscript cites reference ids that were not supplied")
    return value


def latex_escape(value):
    chars = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#",
             "%": r"\%", "_": r"\_", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}
    return "".join(chars.get(c, c) for c in str(value))


def _tex_prose(text):
    parts, start = [], 0
    for match in CITATION.finditer(text):
        parts += [latex_escape(text[start:match.start()]), r"\cite{" + ",".join(x.strip() for x in match.group(1).split(",")) + "}"]
        start = match.end()
    return "".join(parts) + latex_escape(text[start:])


def _bibtex(refs):
    entries = []
    for ref in refs:
        fields = {"title": ref["title"]}
        if ref["authors"]: fields["author"] = " and ".join(ref["authors"])
        for k in ("year", "doi", "url"):
            if ref[k] is not None: fields[k] = ref[k]
        entries.append("@misc{" + ref["id"] + ",\n" + ",\n".join("  " + k + " = {" + latex_escape(v) + "}" for k, v in fields.items()) + "\n}")
    return "\n\n".join(entries) + "\n"


def _asset_location(manuscript, asset):
    if asset.get("section"):
        return asset["section"]
    for section in manuscript["sections"]:
        if re.search(r"结果|实验|results|experiments", section["heading"], re.I):
            return section["heading"]
    return None


def _tex(manuscript, asset_paths, profile=None):
    from .typography import font_profile
    p=profile or font_profile()
    heading_weight=r'\bfseries' if p.get('heading_bold',True) else r'\mdseries'
    zh = manuscript["language"] == "zh"
    lines = [r"\documentclass[11pt,letterpaper]{article}", r"\usepackage[margin=1in]{geometry}",
             r"\usepackage{fontspec}", r"\usepackage{graphicx}", r"\usepackage{booktabs,longtable,array}",
             r"\usepackage[hidelinks]{hyperref}", r"\usepackage{amsmath,amssymb}",
             r"\usepackage{xcolor}",r"\pagecolor{white}",
             r"\usepackage{caption}", r"\captionsetup{font={small,color=black}}", r"\setlength{\parskip}{5pt}",
             r"\setlength{\heavyrulewidth}{1pt}",r"\setlength{\lightrulewidth}{0.5pt}"]
    if zh:
        lines += [r"\usepackage[UTF8,scheme=plain,fontset=none,heading=true]{ctex}",
            r"\setCJKmainfont[BoldFont={"+p['cjk_bold']+r"},ItalicFont={"+p['body_cjk']+r"},BoldItalicFont={"+p['cjk_bold']+r"}]{"+p['body_cjk']+"}",
            r"\setCJKsansfont[BoldFont={"+p.get('heading_cjk_bold',p['heading_cjk']+' Bold')+r"},ItalicFont={"+p['heading_cjk']+r"}]{"+p['heading_cjk']+"}",
            r"\ctexset{section={format=\color{black}\sffamily"+heading_weight+r"\fontsize{14}{18}\selectfont},subsection={format=\color{black}\sffamily"+heading_weight+"}}",
            r"\renewcommand{\abstractname}{摘要}",r"\renewcommand{\refname}{参考文献}",
            r"\renewcommand{\figurename}{图}",r"\renewcommand{\tablename}{表}"]
    lines += [r"\setmainfont[BoldFont={"+p['body_latin']+r" Bold},ItalicFont={"+p['body_latin']+r" Italic},BoldItalicFont={"+p['body_latin']+r" Bold Italic}]{"+p['body_latin']+"}",
              r"\setsansfont{"+p['heading_latin']+"}",
              r"\title{\color{black}\sffamily"+heading_weight+r"\fontsize{20}{25}\selectfont " + _tex_prose(manuscript["title"]) + "}",
              r"\author{" + r" \and ".join(latex_escape(a) for a in manuscript["authors"]) + "}",
              r"\date{}", r"\begin{document}\color{black}", r"\maketitle"]
    if manuscript["abstract"]: lines += [r"\begin{abstract}", _tex_prose(manuscript["abstract"]), r"\end{abstract}"]
    def assets(section):
        result = []
        for index, table in enumerate(manuscript["tables"]):
            if _asset_location(manuscript, table) != section: continue
            columns = len(table["headers"])
            width = max(.09, .94 / columns - .02)
            result += [r"\begingroup\color{black}\renewcommand{\arraystretch}{1.25}",
                       r"\begin{longtable}{" + "".join(r">{\centering\arraybackslash}"+f"m{{{width:.3f}\\linewidth}}" for _ in range(columns)) + "}",
                       r"\caption{" + _tex_prose(table["caption"]) + r"}\\", r"\toprule",
                       " & ".join(latex_escape(v) for v in table["headers"]) + r" \\", r"\midrule\endfirsthead",
                       r"\toprule", " & ".join(latex_escape(v) for v in table["headers"]) + r" \\", r"\midrule\endhead"]
            result += [" & ".join(latex_escape(v) for v in row) + r" \\" for row in table["rows"]]
            result += [r"\bottomrule", r"\end{longtable}",r"\endgroup"]
        for i, fig in enumerate(manuscript["figures"]):
            if _asset_location(manuscript, fig) != section: continue
            result += [r"\begin{figure}[htbp]\centering", r"\includegraphics[width=\linewidth,height="+str(fig['max_height_inches'])+r"in,keepaspectratio]{" + asset_paths["figure"][i] + "}",
                       r"\caption{" + _tex_prose(fig["caption"]) + "}", r"\end{figure}"]
        for eq in manuscript["equations"]:
            if _asset_location(manuscript, eq) != section: continue
            result += [r"\begin{equation}", eq["latex"], r"\end{equation}"]
        return result
    for section in manuscript["sections"]:
        lines += [r"\section{" + _tex_prose(section["heading"]) + "}"]
        lines += [_tex_prose(p) + "\n" for p in section["paragraphs"]]
        lines += assets(section["heading"])
    lines += assets(None)
    if manuscript["references"]: lines += [r"\bibliographystyle{plain}", r"\bibliography{references}"]
    lines += [r"\end{document}", ""]
    return "\n".join(lines)


def _write_docx(manuscript, dest, assets, profile=None):
    from .typography import font_profile
    profile=profile or font_profile()
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    if any(Path(f["path"]).suffix.lower() == ".pdf" for f in manuscript["figures"]):
        raise ExportError("DOCX figures require PNG/JPEG; convert PDF figures before export")
    if any(not eq["image_path"] for eq in manuscript["equations"]):
        raise ExportError("DOCX equations need a pre-rendered image_path; raw LaTeX is not written as Word math")
    doc = Document()
    sec = doc.sections[0]; sec.page_width = Inches(8.5); sec.page_height = Inches(11)
    sec.top_margin = sec.bottom_margin = sec.left_margin = sec.right_margin = Inches(1)
    def set_fonts(rpr, heading=False, size=11):
        fonts=rpr.get_or_add_rFonts()
        for attr in list(fonts.attrib):
            if 'theme' in attr.lower():del fonts.attrib[attr]
        for slot in ('ascii','hAnsi','cs'):fonts.set(qn('w:'+slot),profile['heading_latin' if heading else 'body_latin'])
        fonts.set(qn('w:eastAsia'),profile['heading_cjk' if heading else 'body_cjk'])
        fonts.set(qn('w:hint'),'eastAsia' if manuscript['language']=='zh' else 'default')
        szcs=rpr.find(qn('w:szCs'))
        if szcs is None:szcs=OxmlElement('w:szCs');rpr.append(szcs)
        szcs.set(qn('w:val'),str(round(size*2)))
        lang=rpr.find(qn('w:lang'))
        if lang is None:lang=OxmlElement('w:lang');rpr.append(lang)
        lang.set(qn('w:val'),'en-US');lang.set(qn('w:eastAsia'),'zh-CN')
    # Normal, linked character styles, and defaults must agree: a theme entry
    # overrides a literal rFonts entry in Word even when font.name looks correct.
    for style in doc.styles:
        set_fonts(style._element.get_or_add_rPr(),style.name.startswith(('Title','Heading')))
    defaults=doc.styles.element.find(qn('w:docDefaults'))
    if defaults is not None:
        default_rpr=defaults.find('.//'+qn('w:rPr'))
        if default_rpr is not None:set_fonts(default_rpr)
    for name, size in (("Normal", 11), ("Title", 20), ("Heading 1", 14), ("Heading 2", 12), ("Caption", 10)):
        style = doc.styles[name]; style.font.size = Pt(size); style.font.color.rgb = RGBColor(0,0,0)
        heading=name.startswith(('Title','Heading'))
        set_fonts(style._element.get_or_add_rPr(),heading,size)
        bold=heading and profile.get('heading_bold',True)
        style.font.bold=bold;style.font.italic=False
        style._element.get_or_add_rPr().get_or_add_bCs().val=bold
        style._element.get_or_add_rPr().get_or_add_iCs().val=False
        style.paragraph_format.space_after = Pt(6 if name == "Normal" else 7)
        if name.startswith("Heading"): style.paragraph_format.space_before = Pt(12); style.paragraph_format.keep_with_next = True
    # Noto's large font metrics otherwise inflate Word's multiplier spacing.
    # Text has a deliberate baseline; inline images override it below.
    doc.styles["Normal"].paragraph_format.line_spacing = Pt(16)
    doc.styles['Title'].paragraph_format.line_spacing = Pt(26)
    doc.styles['Heading 1'].paragraph_format.line_spacing = Pt(20)
    doc.styles['Heading 2'].paragraph_format.line_spacing = Pt(18)
    doc.styles['Caption'].paragraph_format.line_spacing = Pt(14)
    doc.styles["Normal"].paragraph_format.widow_control = True
    for fonts in doc.styles.element.iter(qn('w:rFonts')):
        for attr in list(fonts.attrib):
            if 'theme' in attr.lower():del fonts.attrib[attr]
        for slot in ('ascii','hAnsi','cs','eastAsia'):
            if fonts.get(qn('w:'+slot)) is None:
                fonts.set(qn('w:'+slot),profile['body_cjk' if slot=='eastAsia' else 'body_latin'])
    # Remove inherited title decorations, including theme-style borders.
    ppr = doc.styles["Title"]._element.get_or_add_pPr()
    for node in list(ppr):
        if node.tag == qn("w:pBdr"): ppr.remove(node)
    numbers = {r["id"]: str(i+1) for i, r in enumerate(manuscript["references"])}
    def prose(text):
        return CITATION.sub(lambda m: "[" + ", ".join(numbers[k.strip()] for k in m.group(1).split(",")) + "]", text)
    doc.add_paragraph(prose(manuscript["title"]), "Title")
    if manuscript["authors"]: doc.add_paragraph(" · ".join(manuscript["authors"]))
    if manuscript["abstract"]:
        p = doc.add_paragraph(); p.paragraph_format.keep_with_next = True
        p.add_run("摘要" if manuscript["language"] == "zh" else "Abstract").bold = True
        doc.add_paragraph(prose(manuscript["abstract"]))
    def add_assets(section):
        for index, table in enumerate(manuscript["tables"]):
            if _asset_location(manuscript, table) != section: continue
            cap = doc.add_paragraph(("表 " if manuscript["language"] == "zh" else "Table ") + str(index+1) + "  " + prose(table["caption"]), "Caption")
            cap.paragraph_format.keep_with_next = True
            grid = doc.add_table(rows=1, cols=len(table["headers"])); grid.alignment = WD_TABLE_ALIGNMENT.CENTER; grid.autofit = False
            if len(table["headers"]) > 1:
                widths = [2.1] + [4.4/(len(table["headers"])-1)]*(len(table["headers"])-1)
            else: widths = [6.5]
            for column, width in zip(grid.columns, widths): column.width = Inches(width)
            props = grid._tbl.tblPr
            borders = OxmlElement("w:tblBorders")
            for edge in ("top","left","bottom","right","insideH","insideV","start","end"):
                border=OxmlElement("w:"+edge); border.set(qn("w:val"),"single" if edge in {'top','bottom'} else 'nil'); border.set(qn("w:sz"),"8"); border.set(qn("w:color"),"000000"); borders.append(border)
            props.append(borders)
            table_shade=OxmlElement('w:shd');table_shade.set(qn('w:val'),'clear');table_shade.set(qn('w:fill'),'FFFFFF');props.append(table_shade)
            repeat = OxmlElement("w:tblHeader"); repeat.set(qn("w:val"),"true"); grid.rows[0]._tr.get_or_add_trPr().append(repeat)
            for ridx, rowvalues in enumerate([table["headers"], *table["rows"]]):
                row = grid.rows[0] if ridx == 0 else grid.add_row()
                for cidx, (cell, text, width) in enumerate(zip(row.cells, rowvalues, widths)):
                    cell.width=Inches(width); cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
                    cell.text=prose(text)
                    cellpr=cell._tc.get_or_add_tcPr(); margins=OxmlElement("w:tcMar")
                    for edge in ("top","left","bottom","right"):
                        node=OxmlElement("w:"+edge); node.set(qn("w:w"),"100");node.set(qn("w:type"),"dxa");margins.append(node)
                    cellpr.append(margins)
                    shade=OxmlElement("w:shd");shade.set(qn('w:val'),'clear');shade.set(qn("w:fill"),"FFFFFF");cellpr.append(shade)
                    if ridx == 0:
                        cell_borders=OxmlElement('w:tcBorders');rule=OxmlElement('w:bottom')
                        rule.set(qn('w:val'),'single');rule.set(qn('w:sz'),'4');rule.set(qn('w:color'),'000000');cell_borders.append(rule);cellpr.append(cell_borders)
                    for paragraph in cell.paragraphs:
                        paragraph.paragraph_format.space_before=Pt(0);paragraph.paragraph_format.space_after=Pt(0);paragraph.paragraph_format.line_spacing=Pt(14)
                        # Keep compact numeric tables together; let long tables
                        # paginate with repeating headers instead of chaining all rows.
                        paragraph.paragraph_format.keep_with_next=(len(table["rows"])<=8 and ridx<len(table["rows"]))
                        paragraph.alignment=WD_ALIGN_PARAGRAPH.CENTER
                        for run in paragraph.runs: run.font.size=Pt(10);run.bold=(ridx==0)
            spacer=doc.add_paragraph()
            spacer.paragraph_format.space_before=Pt(0);spacer.paragraph_format.space_after=Pt(5)
            spacer.paragraph_format.line_spacing=Pt(1);spacer.paragraph_format.keep_with_next=False
        from PIL import Image
        for i, figure in enumerate(manuscript["figures"]):
            if _asset_location(manuscript, figure) != section: continue
            image = dest/assets["figure"][i]
            with Image.open(image) as source: width, height = source.size
            # Keep a tall diagram with its caption within a normal half-page
            # block; oversized inline figures otherwise leave the preceding
            # table stranded above a large page gap.
            scale = min(6.5/width, figure["max_height_inches"]/height)
            p = doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER;p.paragraph_format.keep_with_next=True
            p.paragraph_format.line_spacing=1.0
            p.paragraph_format.space_before=Pt(5);p.paragraph_format.space_after=Pt(3)
            p.add_run().add_picture(str(image),width=Inches(width*scale),height=Inches(height*scale))
            caption=doc.add_paragraph(("图 " if manuscript["language"] == "zh" else "Figure ")+str(i+1)+"  "+prose(figure["caption"]),"Caption")
            caption.paragraph_format.keep_with_next=False
            caption.paragraph_format.space_after=Pt(8)
        for i, eq in enumerate(manuscript["equations"]):
            if _asset_location(manuscript, eq) != section: continue
            image=dest/assets["equation"][i]
            with Image.open(image) as source: width,height=source.size
            scale=min(5.8/width,1.2/height)
            p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.line_spacing=1.0
            p.add_run().add_picture(str(image),width=Inches(width*scale),height=Inches(height*scale))
            if eq["caption"]:doc.add_paragraph(prose(eq["caption"]),"Caption")
    for section in manuscript["sections"]:
        doc.add_paragraph(prose(section["heading"]), "Heading 1")
        for text in section["paragraphs"]: doc.add_paragraph(prose(text))
        add_assets(section["heading"])
    add_assets(None)
    if manuscript["references"]:
        doc.add_paragraph("参考文献" if manuscript["language"] == "zh" else "References", "Heading 1")
        for i, ref in enumerate(manuscript["references"], 1):
            text=f"[{i}] " + (", ".join(ref["authors"])+". " if ref["authors"] else "") + ref["title"]
            if ref["year"] is not None: text += f". {ref['year']}"
            if ref["doi"]: text += ". DOI: " + ref["doi"]
            elif ref["url"]: text += ". " + ref["url"]
            paragraph=doc.add_paragraph(text);paragraph.paragraph_format.space_after=Pt(6)
    doc.core_properties.title=manuscript["title"]
    for paragraph in [*doc.paragraphs,*[p for table in doc.tables for row in table.rows for cell in row.cells for p in cell.paragraphs]]:
        heading=paragraph.style.name.startswith(('Title','Heading'))
        for run in paragraph.runs:
            size=(run.font.size or paragraph.style.font.size or Pt(11)).pt
            set_fonts(run._element.get_or_add_rPr(),heading,size)
            run.font.color.rgb=RGBColor(0,0,0)
            if profile['id']=='simsun-three-line':
                run.bold=False;run._element.get_or_add_rPr().get_or_add_bCs().val=False
            if run.bold and not heading and profile['id']=='windows-classic':
                run._element.rPr.rFonts.set(qn('w:eastAsia'),profile['heading_cjk'])
    doc.core_properties.author="; ".join(manuscript["authors"])
    doc.core_properties.subject=""
    doc.save(dest/"manuscript.docx")


def export_manuscript(manuscript, out: Path, formats=("latex", "docx"), *, compile_latex=False, font_profile_name=None):
    from .typography import font_profile,font_preflight
    profile=font_profile(font_profile_name)
    m=validate_manuscript(manuscript)
    font_check=font_preflight(profile,m['language'])
    if not isinstance(formats,(list,tuple)) or not formats or len(set(formats))!=len(formats) or set(formats)-{"latex","docx"}:
        raise ExportError("formats must be a unique list of latex/docx")
    if type(compile_latex) is not bool: raise ExportError("compile_latex must be boolean")
    out=Path(out).resolve()
    files={"latex":"manuscript.tex","docx":"manuscript.docx"}
    if any((out/files[f]).exists() for f in formats): raise ExportError("output already exists; preserve it and use a new destination")
    source_json=json.dumps(m,ensure_ascii=False,allow_nan=False,sort_keys=True,indent=2)
    digest=hashlib.sha256(source_json.encode()).hexdigest()
    old_manifest={}
    if (out/"export-manifest.json").exists():
        old_manifest=json.loads((out/"export-manifest.json").read_text(encoding="utf-8"))
        if old_manifest.get("source_sha256")!=digest:raise ExportError("existing export uses a different manuscript")
        if old_manifest.get('typography',{}).get('profile')!=profile:raise ExportError('existing export uses a different font profile; use a new destination')
    out.mkdir(parents=True,exist_ok=True)
    assets={"figure":[],"equation":[]}
    for kind, items, field in (("figure",m["figures"],"path"),("equation",m["equations"],"image_path")):
        for i,item in enumerate(items,1):
            if not item[field]: assets[kind].append(None);continue
            source=Path(item[field]);relative=f"figures/{kind}-{i:02d}{source.suffix.lower()}";target=out/relative
            target.parent.mkdir(exist_ok=True)
            if target.exists() and target.read_bytes()!=source.read_bytes():raise ExportError("existing figure differs from requested source")
            if not target.exists():shutil.copyfile(source,target)
            assets[kind].append(relative)
    (out/"manuscript-source.json").write_text(source_json,encoding="utf-8")
    paths=dict(old_manifest.get("paths",{}));warnings=[]
    if font_check['missing']:warnings.append('Fonts not locally verified: '+', '.join(font_check['missing']))
    if "latex" in formats:
        (out/"manuscript.tex").write_text(_tex(m,assets,profile),encoding="utf-8")
        (out/"references.bib").write_text(_bibtex(m["references"]),encoding="utf-8")
        paths.update(latex=str(out/"manuscript.tex"),bibtex=str(out/"references.bib"))
    if "docx" in formats:
        _write_docx(m,out,assets,profile);paths["docx"]=str(out/"manuscript.docx")
    configured_tectonic=os.environ.get("REPROPROOF_TECTONIC", "").strip()
    if configured_tectonic:
        compiler=str(Path(configured_tectonic).resolve()) if Path(configured_tectonic).is_file() else None
        engine="tectonic" if compiler else None
        if not compiler:warnings.append("REPROPROOF_TECTONIC does not point to an existing executable")
    else:
        compiler=shutil.which("xelatex")
        engine="xelatex" if compiler else None
        if not compiler:
            compiler=shutil.which("tectonic");engine="tectonic" if compiler else None
    compile_status="compiler_missing" if not compiler else "source_ready"
    compilation={"engine":engine,"attempted":False}
    # Adding a DOCX must not erase a previous LaTeX compilation receipt.
    # It also must not promote a PDF merely rendered by Word into a LaTeX PDF.
    if old_manifest.get("compile_status") == "compiled" and old_manifest.get("paths", {}).get("pdf"):
        previous_pdf=Path(old_manifest["paths"]["pdf"])
        expected=old_manifest.get("compilation",{}).get("pdf_sha256")
        if previous_pdf.is_file() and (not expected or hashlib.sha256(previous_pdf.read_bytes()).hexdigest()==expected):
            compile_status="compiled";compilation=dict(old_manifest["compilation"])
        else:
            compile_status="compiled_output_missing_or_changed"
            warnings.append("previously compiled PDF is missing or changed; compilation is no longer verified")
    elif old_manifest and not compile_latex:
        compile_status=old_manifest.get("compile_status",compile_status)
        compilation=dict(old_manifest.get("compilation",compilation))
    if compile_latex and font_check['missing']:compile_status='fonts_missing'
    if compile_latex and "latex" in paths and compiler and compile_status not in {"compiled","fonts_missing"}:
        if (out/"manuscript.tex").read_text(encoding="utf-8") != _tex(m,assets,profile) or (out/"references.bib").read_text(encoding="utf-8") != _bibtex(m["references"]):
            raise ExportError("only the unchanged generated LaTeX and bibliography can be compiled")
        if (out/"manuscript.pdf").exists():
            raise ExportError("a PDF already exists without a valid LaTeX compilation receipt; preserve it and use a new destination")
        env={k:os.environ[k] for k in ("SYSTEMROOT","WINDIR","COMSPEC","PATH","TEMP","TMP","TMPDIR",
                                     "HOME","USERPROFILE","APPDATA","LOCALAPPDATA","FONTCONFIG_FILE","FONTCONFIG_PATH",
                                     "TECTONIC_CACHE_DIR","XDG_CACHE_HOME") if k in os.environ}
        env.update(openin_any="p",openout_any="p")
        commands=[[compiler,"-no-shell-escape","-halt-on-error","-interaction=nonstopmode","manuscript.tex"]] if engine=="xelatex" else [[compiler,"--untrusted","--keep-logs","--outdir",str(out),"manuscript.tex"]]
        bibtex=shutil.which("bibtex") if engine=="xelatex" else None
        if engine=="xelatex" and m["references"] and not bibtex:
            warnings.append("bibtex is missing; references were not compiled")
            compile_status="bibliography_compiler_missing"
        else:
            if engine=="xelatex":
                if m["references"]:commands.append([bibtex,"manuscript"])
                commands.extend([commands[0],commands[0]])
            compilation["attempted"]=True
            compilation["commands"]=commands
            compilation["shell_escape_enabled"]=False
            compilation["wall_timeout_seconds"]=120 if engine=="tectonic" else 60
            try:
                for i,cmd in enumerate(commands):
                    completed=subprocess.run(cmd,cwd=out,env=env,capture_output=True,timeout=compilation["wall_timeout_seconds"],
                                             creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    (out/f"latex-build-{i}.log").write_bytes(completed.stdout+completed.stderr)
                    if completed.returncode:raise ExportError("LaTeX compiler failed; inspect build log")
                if not (out/"manuscript.pdf").is_file() or not (out/"manuscript.pdf").read_bytes().startswith(b"%PDF"):
                    raise ExportError("LaTeX compiler produced no recognizable PDF")
                paths["pdf"]=str(out/"manuscript.pdf");compile_status="compiled"
                compilation["pdf_sha256"]=hashlib.sha256((out/"manuscript.pdf").read_bytes()).hexdigest()
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                if isinstance(exc,subprocess.TimeoutExpired):
                    stdout=exc.stdout or b"";stderr=exc.stderr or b""
                    if isinstance(stdout,str):stdout=stdout.encode("utf-8",errors="replace")
                    if isinstance(stderr,str):stderr=stderr.encode("utf-8",errors="replace")
                    (out/"latex-timeout.log").write_bytes(stdout+stderr)
                compile_status="failed";compilation["error"]=f"{type(exc).__name__}: {exc}"
    validation={"structure_valid":True,"citations_resolved":True,"source_sha256":digest,
                "docx_render_required":"docx" in paths,"layout_verified":False,
                "equation_representation":"rendered_image" if m["equations"] and "docx" in paths else "none",
                "latex_text_escaped":True,"scientific_claims_verified_by_exporter":False}
    validation["figure_hashes"]={relative:hashlib.sha256((out/relative).read_bytes()).hexdigest()
                                  for values in assets.values() for relative in values if relative}
    result={"schema_version":1,"out_dir":str(out),"paths":paths,"compile_status":compile_status,
            "compilation":compilation,"validation":validation,"warnings":warnings,"source_sha256":digest,'typography':font_check}
    (out/"export-manifest.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",required=True,type=Path);parser.add_argument("--out",required=True,type=Path)
    parser.add_argument("--formats",nargs="+",choices=("latex","docx"),default=["latex","docx"])
    parser.add_argument("--compile-latex",action="store_true")
    parser.add_argument('--font-profile',choices=('simsun-three-line','academic-noto','windows-classic'),default=None)
    args=parser.parse_args()
    result=export_manuscript(json.loads(args.input.read_text(encoding="utf-8-sig")),args.out,tuple(args.formats),compile_latex=args.compile_latex,font_profile_name=args.font_profile)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    if hasattr(sys.stdout,"reconfigure"):sys.stdout.reconfigure(encoding="utf-8")
    main()
