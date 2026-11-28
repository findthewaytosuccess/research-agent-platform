"""Bounded checks on model paraphrases; only a faithfully quoted passage is extractive."""
from decimal import Decimal
import re
import unicodedata


_PAGE = re.compile(r"\[P\d+:L\d+\]", re.I)
_SENTENCE_END = re.compile(r"[。！？!?]|[.](?=\s|$)|\r?\n[ \t]*\r?\n")
_ABBREVIATION = re.compile(r"(?:\b(?:e\.g|i\.e|et al|approx|fig|eq|vs|dr|prof)|\b[A-Z])\.$", re.I)
_NUMBER = r"(?<![A-Za-z0-9_.])[-+−]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?"
_UNITS = r"(%|个百分点|ms|milliseconds?|seconds?|sec|s|minutes?|min|hours?|h|mg|kg|g|mm|km|cm|m|kPa|MPa|Pa|kW|W|mL|L|°C|K|Hz)(?![a-zA-Z])"
_NUM_UNIT = re.compile(r"(" + _NUMBER + r")\s*(?:" + _UNITS + r")?")
_UNIT_ALIASES = {"seconds":"s","second":"s","sec":"s","milliseconds":"ms","millisecond":"ms",
                 "minutes":"min","minute":"min","hours":"h","hour":"h"}
_RISE = re.compile(r"上升|升至|升高|增加|提高|增大|高于|\b(?:increas(?:e|es|ed)|rose|higher|greater)\b", re.I)
_FALL = re.compile(r"下降|降至|降低|减少|减小|低于|\b(?:decreas(?:e|es|ed)|fell|lower|smaller|reduc(?:e|es|ed))\b", re.I)
_SIGNIFICANCE = re.compile(r"显著|\bstatistically significant\b|\bsignificantly\b", re.I)
_COMPARE = re.compile(r"优于|劣于|好于|差于|胜过|高于|低于|比.{1,32}(?:更|高|低)|相比|相较|\b(?:outperform\w*|better than|worse than|higher than|lower than|compared (?:with|to))\b", re.I)
_NAME = r"(?<![A-Za-z0-9_-])([A-Za-z][A-Za-z0-9_-]*)"
_BETTER = re.compile(_NAME + r"\s*(?:优于|胜过|好于|outperforms?|performed better than|is better than)\s*" + _NAME, re.I)
_WORSE = re.compile(_NAME + r"\s*(?:逊于|不如|劣于|is worse than|performed worse than)\s*" + _NAME, re.I)


def _clean(text):
    return _PAGE.sub("", unicodedata.normalize("NFKC", text)).strip()


def source_sentences(hit, *, min_length=16):
    """Yield offsets and verbatim sentences, excluding cut edges and the reference list."""
    text = hit["text"]
    start = 0
    complete_start = hit.get("begins_at_boundary", hit.get("char_start") == 0)
    for match in _SENTENCE_END.finditer(text):
        end = match.end()
        if match.group() == "." and _ABBREVIATION.search(text[max(start, end - 15):end]):
            continue
        raw = text[start:end]
        quote = raw.strip()
        if re.search(r"(?im)^\s*(?:references|参考文献)\s*$", text[start:end]):
            break
        if (complete_start and match.group().strip() and min_length <= len(quote) <= 600
                and not (end == len(text) and hit.get("ends_mid_token"))):
            yield start + len(raw) - len(raw.lstrip()), quote
        start = end
        complete_start = True


def _pairs(text):
    pairs = {(a.casefold(), b.casefold()) for a, b in _BETTER.findall(text)}
    return pairs | {(b.casefold(), a.casefold()) for a, b in _WORSE.findall(text)}


def _quantities(text):
    return {(Decimal(value.replace("−", "-")), _UNIT_ALIASES.get(unit, unit))
            for value, unit in _NUM_UNIT.findall(text)}


def contains_complete_statement(statement, source):
    """Avoid turning the 'A worked' fragment of 'It is untrue that A worked' into evidence."""
    # Preserve decimal points inside numbers. PDF page tags do not change sentence boundaries.
    # A tagged, page-leading appendix heading is a separate block. Joining it
    # to the following sentence incorrectly withholds an otherwise exact quote.
    # Ordinary wrapped lines remain joined so cross-line negations are retained.
    source = re.sub(r"(?im)^([ \t]*\[P\d+:L1\][ \t]*(?:附录[ \t]*[A-Z0-9一二三四五六七八九十]+|Appendix[ \t]+[A-Z0-9]+)(?:[ \t:：][^\r\n]*)?)[ \t]*$",
                    lambda m:"\n\n"+m.group(1)+"\n\n", source)
    text = _clean(source)
    pieces = re.split(r"(?<=[。！？!?；;])|(?<=\.)(?:\s+|$)|\n[ \t]*\n", text)
    def normalize(value):
        return " ".join(_clean(value).split()).strip(" .。;；")
    target = normalize(statement)
    return bool(target) and any(normalize(piece) == target for piece in pieces)


def assess_statement(statement, quotes):
    """Reject explicit contradictions; mark unproved paraphrases for human review.

    Numerical checks do not attempt implicit unit conversion or translation. A
    paraphrase that passes them may still change the object, baseline or scope.
    """
    statement = _clean(statement)
    quotes = [_clean(q) for q in quotes]
    normalize = lambda s: " ".join(s.split()).strip(" .。;；")
    if any(normalize(statement) == normalize(quote) for quote in quotes):
        return {"status": "exact_quote", "citation_located": True, "requires_review": False,
                "scope": "逐字摘录；适用范围仍依赖原文上下文。"}
    cited = "\n".join(quotes)
    numbers = _quantities(statement)
    sources = _quantities(cited)
    for value, unit in sorted(numbers):
        if not any(num == value for num, _ in sources):
            raise ValueError(f"引文不含主张中的数值 {value}")
        if unit and (value, unit) not in sources:
            raise ValueError(f"引文与所写数值的单位不一致或缺失：{value} {unit}")
    rise, fall = bool(_RISE.search(statement)), bool(_FALL.search(statement))
    if ((rise and not fall and _FALL.search(cited) and not _RISE.search(cited))
            or (fall and not rise and _RISE.search(cited) and not _FALL.search(cited))):
        raise ValueError("陈述与引文的增减方向相反")
    source_pairs = _pairs(cited)
    if any((b, a) in source_pairs and (a, b) not in source_pairs for a, b in _pairs(statement)):
        raise ValueError("主张与引文的比较组和基线方向相反")
    high_risk = bool(numbers or rise or fall or _COMPARE.search(statement) or _SIGNIFICANCE.search(statement))
    return {"status": "needs_author_review", "citation_located": True, "requires_review": True,
            "withhold": high_risk,
            "scope": "数值、单位及可识别的方向已检查；释义的对象、基线和适用条件仍需核对。"}
