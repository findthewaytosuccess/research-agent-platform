"""Prepare a local multi-document corpus with source/page/line provenance."""
import hashlib
import io
import json
import uuid
from pathlib import Path
from .planner import build_plan


def save_text(path: Path, text: str):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_data(path: Path, value):
    save_text(path, json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def read_source(path: Path):
    if not path.is_file() or path.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("请使用存在且不超过 12 MiB 的文件：" + path.name)
    raw = path.read_bytes()
    suffix = path.suffix.lower()
    pages = []
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as e:
            raise ValueError("读取 PDF 需安装 pypdf（也可导出 UTF-8 文本后重新运行）。") from e
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise ValueError("请先提供可读取的 PDF：" + path.name)
        for i, page in enumerate(reader.pages, start=1):
            pages.append((i, page.extract_text() or ""))
    elif suffix in {".md", ".txt", ".csv"}:
        pages = [(None, raw.decode("utf-8-sig"))]
    else:
        raise ValueError("支持 UTF-8 .txt/.md/.csv 或可提取文本的 .pdf：" + path.name)
    if not any(text.strip() for _, text in pages):
        raise ValueError("文件无可提取文本。扫描 PDF 需先做 OCR：" + path.name)
    return hashlib.sha256(raw).hexdigest(), pages


def make_corpus(paths: list, dest: Path):
    if not paths or len(paths)>12:
        raise ValueError("每次研究请提供 1–12 份材料。")
    lines, mapping, sources = [], [], []
    for number, path in enumerate(paths, start=1):
        file_id = f"S{number}"
        sha, pages = read_source(path)
        sources.append({"id": file_id, "name": path.name, "sha256": sha,
                        "empty_pages":[pg for pg, body in pages if pg and not body.strip()]})
        for page, body in pages:
            for original_line, text in enumerate(body.splitlines(), start=1):
                if not text.strip():
                    continue
                page_token = f":p{page}" if page else ""
                label = f"{file_id}{page_token}:L{original_line}"
                lines.append(f"[{label}] {text}")
                mapping.append({"corpus_line":len(lines), "source_id":file_id, "page":page,
                                "line":original_line, "label":label})
    corpus = "\n".join(lines) + "\n"
    if len(corpus.encode("utf-8"))>2*1024*1024:
        raise ValueError("合并材料超过 2 MiB。请选与问题相关的章节。")
    save_text(dest/"corpus.txt", corpus)
    write_data(dest/"sources.json",{"sources":sources,"line_map":mapping})
    return sources, mapping


def render(report: dict, sources: list, mapping: list) -> str:
    lines = ["# 科研工作记录", "", report["question"], "",
             "## 当前证据状态", "", "本记录保存实际完成的资料取阅与研究动作；是否完成规划及实验见后文停止原因。总研究问题仍待验证。", "",
             f"规划模式：{report['provider']}。实际模型：{report.get('model') or '无'}。", "", "## 来源", ""]
    for s in sources:
        lines.append(f"- {s['id']} · {s['name']} · SHA-256 {s['sha256']}")
    lines.extend(["", "## 本次取阅的来源片段", ""])
    for block in report["source_evidence"]:
        for excerpt in block["excerpts"]:
            n=excerpt["line"]
            if n < 1 or n > len(mapping):
                raise ValueError("引用位置越界。")
            lines.append(f"- {excerpt['text']}" + (" …（局部摘录）" if excerpt.get("truncated") else ""))
    if not report["source_evidence"]:
        lines.append("未找到可用片段。")
    for title, values in [("可检验的后续步骤",report["proposed_steps"]),("尚待补充的证据",report["open_questions"])]:
        lines.extend(["", "## "+title, ""])
        lines.extend(f"- {v}" for v in values)
    return "\n".join(lines) + "\n"


def investigate(question: str, sources: list, provider: str, out: Path,
                discovery_query: str = "", cases: tuple = (), *, max_actions=16,
                max_experiments=2, policy="adaptive", respond=None):
    from .planner import short_text
    question = short_text(question, 1600, "question")
    if provider not in {"offline", "deepseek", "local"}:
        raise ValueError("unknown provider")
    sources, cases = [Path(p) for p in sources], [Path(p) for p in cases]
    if provider == "deepseek":
        # This starter only has authorization to send its public/synthetic examples.
        allowed = Path(__file__).resolve().parents[1] / "examples"
        if any(not p.resolve().is_relative_to(allowed) for p in sources + cases):
            raise ValueError("DeepSeek currently accepts bundled examples only; use offline/local for private data.")
    dest = Path(out).resolve() / ("study-" + uuid.uuid4().hex)
    dest.mkdir(parents=True)
    try:
        if sources:
            materials, mapping = make_corpus(sources, dest)
        else:
            materials, mapping = [], []
            save_text(dest / "corpus.txt", "")
            write_data(dest / "sources.json", {"sources": [], "line_map": []})
        from .workflow import Workflow
        return Workflow(question, dest, materials, mapping, cases, provider,
                        max_actions, max_experiments, policy, discovery_query, respond).run()
    except Exception:
        save_text(dest / "INCOMPLETE.txt", "研究流程未完成，请检查终端错误。此目录不能作为完成的研究报告。\n")
        raise
