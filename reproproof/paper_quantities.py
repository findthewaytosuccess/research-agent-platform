"""Bind a free answer that is a single measured quantity to numbers in verified source spans."""

from decimal import Decimal, InvalidOperation
import re
import unicodedata

# Convert only explicit scale factors and dimension-compatible units.
_UNITS = {}


def _unit(names, dimension, factor):
    for name in names.split("|"):
        _UNITS[name.casefold()] = (dimension, Decimal(factor))


_unit("ms|millisecond|milliseconds|毫秒", "time", "0.001")
_unit("s|sec|second|seconds|秒", "time", "1")
_unit("min|minute|minutes|分钟", "time", "60")
_unit("h|hr|hour|hours|小时", "time", "3600")
_unit("d|day|days|天", "time", "86400")
_unit("mm|millimeter|millimeters|millimetre|millimetres|毫米", "length", "0.001")
_unit("cm|centimeter|centimeters|centimetre|centimetres|厘米", "length", "0.01")
_unit("m|meter|meters|metre|metres|米", "length", "1")
_unit("%|percent|per cent|百分比", "percent", "1")
_unit("percentage point|percentage points|个百分点", "percentage_points", "1")
_unit("gb|gigabyte|gigabytes", "bytes", "1000000000")
_unit("mb|megabyte|megabytes", "bytes", "1000000")
_unit("kb|kilobyte|kilobytes", "bytes", "1000")
_unit("bytes|byte", "bytes", "1")
_unit(
    "tokens|token|words|word|trials|trial|samples|sample|parameters|parameter|utterances|utterance|questions|question|examples|example|个|条|次",
    "count",
    "1",
)
_unit("Hz", "frequency", "1")
_unit("kHz", "frequency", "1000")
_unit("MHz", "frequency", "1000000")
_unit("BLEU points|BLEU", "bleu", "1")
_unit("mg|milligrams", "mass", "0.001")
_unit("g|grams", "mass", "1")
_unit("kg|kilograms", "mass", "1000")

_SCALES = {
    "k": 1000,
    "thousand": 1000,
    "千": 1000,
    "million": 1000000,
    "billion": 1000000000,
    "万": 10000,
    "亿": 100000000,
}
SMALL_COUNTS = dict(
    zip(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(),
        range(21),
    )
)


def _alts(words):
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_FLOAT = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d{1,3})?|\.\d+"
_VALUE = re.compile(
    r"(?<![\w#])(?P<num>[+-]?(?:"
    + _FLOAT
    + r")|"
    + _alts(SMALL_COUNTS)
    + r")(?P<scale>\s*(?:"
    + _alts(_SCALES)
    + r")(?![a-zA-Z]))?(?:\s*(?P<unit>"
    + _alts(_UNITS)
    + r")(?![a-zA-Z]))?(?![a-zA-Z0-9_])",
    re.I,
)
_INDEX = re.compile(
    r"(?:#|\[|\b(?:table|figure|fig\.?|equation|eq\.?|experiment|reference|citation|section|appendix)\s*)$",
    re.I,
)
_DIFF = re.compile(
    r"difference|gap|how (?:much|many) (?:more|less|fewer)|by how much|相差|差值|差距",
    re.I,
)
_RATIO = re.compile(
    r"ratio|relative change|percentage change|percent increase|what percent|percentage of|比例|百分比|相对增",
    re.I,
)


def is_physical_unit(word):
    unit = _UNITS.get(word.casefold())
    return bool(unit and unit[0] != "count")


def _clean(s):
    s = unicodedata.normalize("NFKC", s).replace("−", "-").replace("$", "")
    return re.sub(
        r"(?<=\d)M(?=\s+(?:tokens?|words?|parameters?|samples?|examples?)\b)",
        " million",
        s,
    )


def _parsed(match):
    num = match["num"].casefold().replace(",", "")
    value = Decimal(SMALL_COUNTS[num]) if num in SMALL_COUNTS else Decimal(num)
    scale = (match["scale"] or "").strip().casefold()
    unit = (match["unit"] or "").casefold()
    dimension, factor = _UNITS.get(unit, ("count" if scale else "", Decimal(1)))
    return value * _SCALES.get(scale, 1) * factor, dimension


def _scalar(text):
    text = _clean(text).strip().rstrip(".。").strip()
    text = re.sub(
        r"^(?:approximately|about|roughly|around|约为|大约|约)\s*", "", text, flags=re.I
    )
    return _VALUE.fullmatch(text)


def _found(span):
    text = _clean(span["quote"])
    for m in _VALUE.finditer(text):
        if _INDEX.search(text[max(0, m.start() - 20) : m.start()]):
            continue
        yield _parsed(m)


def _same(target, found):
    value, dim = target
    n, source_dim = found
    return value == n and (dim == source_dim or {dim, source_dim} <= {"", "count"})


def scalar_check(question, answer, citations, derivation=None):
    """Return None outside the scalar contract. Unit conversion and derivation use Decimal."""
    scalar = _scalar(answer)
    if not scalar and re.search(
        r"how (?:many|much|long)|\b(?:size|percentage|fraction|ratio|duration|threshold|score)\b|多少|多长|百分比|阈值",
        question,
        re.I,
    ):
        matches = list(_VALUE.finditer(_clean(answer)))
        if len(matches) == 1 and not _INDEX.search(
            _clean(answer)[: matches[0].start()]
        ):
            scalar = matches[0]
    if not scalar:
        return None
    target = _parsed(scalar)
    if not target[1]:
        # A bare answer may inherit an explicit requested unit (e.g. 'how many milliseconds').
        specified = re.search(
            r"(?:how many|in units of|measured in|expressed in|in)\s+("
            + _alts(_UNITS)
            + r")(?!\w)",
            question,
            re.I,
        )
        if specified:
            dimension, factor = _UNITS[specified[1].casefold()]
            target = (target[0] * factor, dimension)
    for c in citations:
        if any(_same(target, v) for v in _found(c)):
            return dict(
                status="direct",
                value=answer,
                source=c.get("evidence_id", c["source"]),
                start=c["start"],
                end=c["end"],
                **({"count_value": format(target[0].to_integral_value(), "f")}
                   if target[1] in {"", "count"} and target[0] >= 0 and target[0] == target[0].to_integral_value() else {}),
            )
    failed = dict(status="unverified", value=answer)
    if not isinstance(derivation, dict):
        return failed
    op = derivation.get("operation")
    operands = derivation.get("operands")
    if (op == "difference" and not _DIFF.search(question)) or (
        op in ("ratio", "percentage") and not _RATIO.search(question)
    ):
        return failed
    if (
        op not in ("difference", "ratio", "percentage", "percent_change")
        or not isinstance(operands, list)
        or len(operands) != 2
    ):
        return failed
    change = bool(
        re.search(
            r"percent(?:age)? (?:change|increase|decrease)|relative change|相对变化",
            question,
            re.I,
        )
    )
    if op == "percent_change" and not change or change and op == "percentage":
        return failed
    values = []
    bindings = []
    for item in operands:
        if not isinstance(item, dict) or not isinstance(item.get("value"), str):
            return failed
        parsed = _scalar(item["value"])
        if not parsed:
            return failed
        val = _parsed(parsed)
        cited = next(
            (
                c
                for c in citations
                if c.get("window_id") == item.get("id")
                and any(_same(val, f) for f in _found(c))
            ),
            None,
        )
        if not cited:
            return failed
        bindings.append(
            dict(
                value=item["value"],
                source=cited.get("evidence_id", cited["source"]),
                start=cited["start"],
                end=cited["end"],
            )
        )
        values.append(val)
    (first, u), (second, v) = values
    if u != v or (
        first == second
        and all(bindings[0][k] == bindings[1][k] for k in ("source", "start", "end"))
    ):
        return failed
    try:
        if op == "difference":
            computed = (first - second, u)
        elif second and op == "percent_change":
            computed = ((first - second) / second * 100, "percent")
        elif second:
            computed = (
                first / second * (100 if op == "percentage" else 1),
                "percent" if op == "percentage" else "",
            )
        else:
            return failed
    except (ArithmeticError, InvalidOperation):
        return failed
    if not _same(target, computed):
        return failed
    return dict(
        status="recomputed",
        value=answer,
        operation=op,
        operands=bindings,
        result=str(computed[0]),
        dimension=computed[1],
    )
