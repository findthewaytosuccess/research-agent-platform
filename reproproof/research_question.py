"""Separate the scientific request from directions for rendering the user-facing answer."""

import re
from .literature_answer import options

_RENDER = re.compile(
    r"(?:^|(?<=[.!?。！？])\s+)(?:"
    r"(?:in (?:your|the) final (?:answer|conclusion)[, ]*)?(?:end with|include exactly|output exactly|return only|respond only|format (?:your|the) answer|final answer\s*:)|"
    r"(?:if (?:the (?:paper|evidence)|you cannot).{0,100}?(?:end with|return|output))|"
    r"(?:用|请用)(?:中文|英文).{0,8}(?:作答|回答)|(?:最终答案|最后一行|输出格式|展示格式)\s*[：:])",
    re.I,
)


def scientific(raw):
    lines = []
    for line in str(raw).splitlines():
        if re.match(r"\s*(?:\([A-Z]\)|[A-Z][.)、])\s+", line):
            continue
        m = _RENDER.search(line)
        if m:
            line = line[: m.start()]
        if not line.strip():
            continue
        if re.match(
            r"^(only use the provided|answer this scientific literature multiple.choice|the (?:labels|options) .+ substantive|do not execute experiments|classify the scientific claim using)",
            line,
            re.I,
        ):
            # A scientific question may share a line with instructions; preserve its final interrogative.
            questions = [s for s in re.split(r"(?<=[.!?])\s+", line) if s.endswith("?")]
            line = " ".join(questions)
        if line.strip():
            lines.append(line.strip())
    return "\n".join(lines).strip()


def task(raw):
    choices = options(raw)
    labels = {
        k: re.split(r"\s*\(", v, 1)[0].strip().casefold() for k, v in choices.items()
    }
    if set(labels.values()) == {"yes", "no", "maybe"}:
        mapping = {"yes": "supports", "no": "refutes", "maybe": "uncertain"}
    elif set(labels.values()) == {"support", "contradict", "noinfo"}:
        mapping = {
            "support": "supports",
            "contradict": "refutes",
            "noinfo": "uncertain",
        }
    else:
        mapping = {}
    question = scientific(raw)
    last = str(raw).splitlines()
    if not question and last:
        question = next(
            (
                x.strip()
                for x in reversed(last)
                if x.strip() and not re.match(r"^\s*\([A-Z]\)", x)
            ),
            "",
        )
    return dict(
        question=question,
        choices=choices,
        relations={k: mapping[v] for k, v in labels.items()} if mapping else {},
        final_line=bool(re.search(r"final answer\s*:|最终答案\s*[：:]", raw, re.I)),
        final_prefix="zh"
        if "最终答案" in raw and not re.search(r"final answer\s*:", raw, re.I)
        else "en",
        language="English"
        if re.search(r"in English|英文", raw, re.I)
        else "Chinese"
        if re.search(r"中文", raw)
        else "user",
        unanswerable="Unanswerable"
        if re.search(r"\bunanswerable\b", raw, re.I)
        else None,
    )


def plain_count(spec, raw):
    """Keep ordinary count receipts compatible; formatted paper questions use the typed verifier."""
    if spec["choices"] or spec["final_line"] or spec["unanswerable"]:
        return None
    from .count_answer import count_question
    return count_question(raw)


def paper_fact(spec, raw, supplied):
    if spec["choices"]:
        return True
    q = spec["question"]
    if re.search(
        r"(?:cross[- ]paper|across (?:papers|studies)|跨(?:论文|文献)|比较(?:这|这两|多)篇|systematic review|literature review|design an experiment)",
        q,
        re.I,
    ):
        return False
    return bool(
        (supplied or re.search(r"paper|article|publication|论文|文献", q, re.I))
        and (
            spec["final_line"]
            or re.search(
                r"[?？]|^(?:what|which|how|when|where|does|did|is|are|是否|请问)",
                q,
                re.I,
            )
        )
    )
