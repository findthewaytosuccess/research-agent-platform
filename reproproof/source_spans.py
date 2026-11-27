"""Original-source coordinates for evidence, including PDF whitespace and complete statements."""

import re


def locate(text, quote, *, start=None, end=None):
    """Map whitespace-only display differences back to one unambiguous original slice."""
    if not isinstance(text, str) or not isinstance(quote, str) or not quote.strip():
        return None
    if start is not None or end is not None:
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= len(text)
        ):
            return None
        return (
            (start, end)
            if " ".join(text[start:end].split()) == " ".join(quote.split())
            else None
        )
    parts = re.findall(r"\S+", quote.strip())
    separator = (
        r"(?:\s|\[P\d+:L\d+\])+" if re.search(r"\[P\d+:L\d+\]", text) else r"\s+"
    )
    matches = re.finditer(separator.join(map(re.escape, parts)), text)
    first = next(matches, None)
    return first.span() if first and next(matches, None) is None else None


def blocks(text, target=1100):
    """Partition on original sentence / paragraph boundaries. Never invent a sentence ending."""
    boundaries = [0]
    for m in re.finditer(
        r'[。！？!?](?:[”"])?(?=\s|$|[\u3400-\u9fff])|\.(?=\s|$)|\n[ \t]*\n|\n(?=[^\n]*\|)',
        text,
    ):
        if m.end() > boundaries[-1]:
            boundaries.append(m.end())
    if len(text) > boundaries[-1]:
        boundaries.append(len(text))
    start = 0
    last = 0
    for stop in boundaries[1:]:
        if stop - start > target and last > start:
            yield start, last
            start = last
        # Oversized sentences have to be chunked. Their edges remain explicitly detectable.
        while stop - start > 2 * target:
            yield start, start + target
            start += target
        last = stop
    if last > start:
        yield start, last


def context_span(text, start, end):
    """Recover containing sentence(s) or table rows, including qualifiers on either side."""
    left = list(re.finditer(r"(?<=[。！？!?])|(?<=\.)\s+|\n[ \t]*\n", text[:start]))
    lo = left[-1].end() if left else 0
    if end and re.search(r'[。！？.!?][”"]?$', text[:end].rstrip()):
        hi = end
    else:
        m = re.search(r"[。！？!?]|\.(?=\s|$)|\n[ \t]*\n", text[end:])
        hi = end + m.end() if m else len(text)
    return lo, hi


def table_scope(text, start, end):
    lines = list(re.finditer(r"[^\n]+(?:\n|$)", text))
    at = next((i for i, l in enumerate(lines) if l.start() <= start < l.end()), None)
    if at is None:
        return start, end, False
    is_row = lambda l: "|" in l.group() or "\t" in l.group()
    first = last = at
    while (
        first > 0
        and is_row(lines[first - 1])
        and lines[first - 1].end() == lines[first].start()
    ):
        first -= 1
    while (
        last + 1 < len(lines)
        and is_row(lines[last + 1])
        and lines[last].end() == lines[last + 1].start()
    ):
        last += 1
    if last + 1 < len(lines) and re.match(
        r"\s*(?:note|footnote|\*|注[:：])", lines[last + 1].group(), re.I
    ):
        last += 1
    return (
        lines[first].start(),
        lines[last].end(),
        first < last
        and bool(re.search(r"[a-zA-Z\u3400-\u9fff]", lines[first].group())),
    )


def complete_coverage(length, intervals):
    edge = 0
    for a, b in sorted(intervals):
        if a > edge:
            return False
        edge = max(edge, b)
    return length > 0 and edge >= length
