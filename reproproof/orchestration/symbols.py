"""Locate parameter definitions in PDFs where user-facing symbol names differ from glyphs."""

import re
import unicodedata


def words(text):
    norm = unicodedata.normalize("NFKC", text).lower()
    norm = "".join(
        " " + unicodedata.name(c).split(" LETTER ")[-1].lower()
        if "GREEK SMALL LETTER " in unicodedata.name(c, "")
        else c
        for c in norm
    )
    return {w.rstrip("s") for w in re.findall(r"[a-z]+[0-9]*", norm) if len(w) > 2}


def definitions(text, query, limit=6):
    terms = words(query) - words(
        "provided evidence exact value source paper numerical author implementation requested should must supply documented corresponding require which this that from with they missing"
    )
    candidates = []
    for m in re.finditer(r"(?m)^", text):
        start = max(0, m.start() - 85)
        span = text[start : start + 640]
        common = words(span) & terms
        symbols = sum(any(c.isdigit() for c in t) for t in common)
        definitional = bool(
            re.search(r"\b(default|defined|setting|definition)\w*", span, re.I)
        )
        weight = (
            len(common)
            + 3 * symbols
            + 4 * ("default" in common)
            + 2 * (definitional and symbols > 0)
        )
        candidates.append((-weight, start, span))
    result = []
    for _, i, span in sorted(candidates):
        if all(abs(i - j) > 320 for j, _ in result):
            result.append((i, span))
        if len(result) == limit:
            break
    return result
