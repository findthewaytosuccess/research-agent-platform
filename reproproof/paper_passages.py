"""Locate research evidence across the whole document under a fixed reading budget."""
import re

from .rag import _tokens

_WINDOW = 700
# Section names and research fields in Chinese and English. Match specific field
# terminology, not an arbitrary occurrence of "method" somewhere in a sentence.
_FIELDS = re.compile(
    r"样本量|样本数|受试者|数据集|训练集|测试集|基线|消融|标准差|超参数|附录|误差|局限|置信区间|"
    r"\b(?:sample size|samples|participants|dataset|training set|test set|baseline|ablation|hyperparameters?|"
    r"appendix|confidence interval|limitations?|standard deviation|rmse|mae|accuracy|regret)\b", re.I)
_HEADING = re.compile(r"(?m)^(?:\[P\d+:L\d+\]\s*)?[\s#\d.]{0,15}(?:methods?|results?|experiments?|"
                      r"appendix|discussion|supplement|table\s+\d+|方法|结果|实验|附录|表\s*\d+)\s*(?:$|[:：.])", re.I)
_QUERY_STOP = {"复现", "这篇", "论文", "请问", "请你", "研究", "paper", "reproduce", "the", "please", "this"}


def _windows(text):
    cursor = 0
    while cursor < len(text):
        end = min(len(text), cursor + _WINDOW)
        if end < len(text):
            split = text.rfind("\n", cursor + _WINDOW // 2, end)
            if split >= 0:
                end = split + 1
        yield cursor, end
        cursor = end


def select_passages(text, query, budget, anchors=()):
    """Return original character ranges in priority order. No synthetic text is cited."""
    if not text or budget <= 0:
        return []
    if len(text) <= budget:
        return [(0, len(text))]
    terms = set(_tokens(query)) - _QUERY_STOP
    ranked = []
    for i, (start, end) in enumerate(_windows(text)):
        body = text[start:end]
        matched = len(terms.intersection(_tokens(body))) if terms else 0
        matches = len(set(m.group().casefold() for m in _FIELDS.finditer(body)))
        score = 4 * matched + min(12, 3 * matches) + (4 if _HEADING.search(body) else 0) + (1 if i == 0 else 0)
        ranked.append((-score, start, end))
    preferred = [(max(0, a - 180), min(len(text), b + 180)) for a, b in anchors]
    ordered = preferred + [(a, b) for _, a, b in sorted(ranked)]
    ranges = []
    for a, b in ordered:
        # Subtract covered intervals so overlapping anchors consume budget only once.
        pending = [(a, b)]
        for c, d in ranges:
            pieces = []
            for left, right in pending:
                if c >= right or d <= left:
                    pieces.append((left, right))
                else:
                    pieces.extend((x, y) for x, y in ((left, c), (d, right)) if x < y)
            pending = pieces
        for start, end in pending:
            end = min(end, start + budget)
            if end > start:
                ranges.append((start, end))
                budget -= end - start
            if not budget:
                return ranges
    return ranges
