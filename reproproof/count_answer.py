"""Extract directly reported counts from the retrieved original sentences."""

import re
from dataclasses import dataclass

from .evidence_grounding import source_sentences
from .literature_answer import evidence_reference
from .paper_quantities import SMALL_COUNTS, is_physical_unit


# Bilingual counted objects allow a Chinese question to be answered from an English paper.
_NOUNS = (
    ("问题", r"(?:评测|测评|测试)?(?:问题|题目|试题)|道题|\bquestions?\b"),
    ("参与者", r"参与者|受试者|被试者?|\bparticipants?\b"),
    ("样本", r"样本|\bsamples?\b"),
    ("试验", r"试验|试次|\btrials?\b"),
    ("实验", r"实验|\bexperiments?\b"),
    ("任务", r"任务|\btasks?\b"),
    ("数据集", r"数据集|\bdatasets?\b"),
    ("文档", r"文档|\bdocuments?\b"),
)
_ASK = re.compile(r"多少|几(?=[个道项次名份篇组种台条])|\bhow many\b|\bwhat (?:is|was) the (?:total )?number of\b", re.I)
_WORDS = "|".join(SMALL_COUNTS)
_COUNT = rf"(?<![a-z0-9.,/+−–—-])(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+|[0-9]+|(?:{_WORDS})(?![a-z-]))(?![0-9]|[.,][0-9])"
_COMPOUND_WORD = re.compile(rf"\b(?:{_WORDS}|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|minus|negative|point)\s+(?:and\s+)?$", re.I)
_MODIFIERS = r"(?:(?:meticulously|carefully|manually|independently|randomly|curated|annotated|selected|verified|distinct|unique|independent|evaluation|benchmark|test)\s+)*"
_FILLER_EN = set("a an the how many what is was were did does do of are in on for by from this that their its "
                 "our they it with paper study dataset benchmark report reports reported reporting contain contains "
                 "contained include includes included comprise comprises consist consists total number evaluation "
                 "please give provide evidence source sources according to authors there recruited enrolled used held".split())
_FILLER_ZH = re.compile(r"请问|根据|这(?:篇|项|个|份)|该|本(?:文|研究)|论文|文献|研究|基准|数据集|"
                        r"一共|总共|总计|总数|数量|数目|共计|包含|包括|含有|含|共有|有|报告|收录|使用|用了|"
                        r"分别|是|为|的|中|里|了|呢|吗|[个道项次名份篇条]")
_EVIDENCE_INSTRUCTION = re.compile(
    r"(?:请|并|同时|给出|提供|附上|引用|注明|指出|标明|给|出|据|原文|依据|证据|出处|来源|引文|引用位置|支持|的|句子|[，,、\s])+|"
    r"(?:(?:please|and|give|provide|cite|quote|include|the|a|an|your|direct|exact|original|sentence|from|paper|"
    r"source|sources|supporting|evidence|citation|citations|answer)\b[\s,]*)+", re.I)
_UNCERTAIN = re.compile(
    r"\b(?:not|never|instead of|rather than|unlike|whereas|compared (?:to|with)|at (?:least|most)|up to|"
    r"over|more than|less than|fewer than|about|approximately|estimated|planned|plans? to|could|might|would|if|"
    r"between|ranging from|per|each)\b|并非|不是|并未|不含|没有|拟|计划|预计|近似|大约|约为|至少|至多|最多|超过|不足|每[个份组次]|相比|分别|"
    r"[0-9]\s*(?:[-–—~～至]|to\b|or\b|或)\s*[0-9]", re.I)
_SUBSET = re.compile(r"\b(?:training|validation|test|pilot)\s+(?:set|split|subset|group|partition)\b|"
                     r"\bsubset\b|(?:训练|验证|测试)(?:集|组)|子集", re.I)
_SELF = re.compile(r"^(?:(?:our|this|the) (?:benchmark|study|dataset|experiment|trial)|we\b|本研究|本文|该(?:基准|数据集|研究))", re.I)
_COUNT_VERB = re.compile(r"(?:\b(?:contains?|contained|includes?|included|comprises?|comprised|has|had|with|"
                         r"consists? of|consisted of|reports?|reported|recruited|enrolled|collected|used|ran|conducted|"
                         r"a total of)(?:\s+a total of)?|包含|包括|共有|收录|含有|含|有|招募|纳入|使用|共计|总计|采集|"
                         r"收集|开展)(?:了)?\s*$", re.I)


@dataclass(frozen=True)
class CountQuestion:
    core: str
    label: str
    noun: str


def _target(core, ask):
    for label, noun in _NOUNS:
        for m in re.finditer(noun, core, re.I):
            if m.start() >= ask.end() and re.fullmatch(rf"\s*(?:[个道项次名份篇条]\s*)?{_MODIFIERS}", core[ask.end():m.start()], re.I):
                return label, noun
            if m.end() <= ask.start() and re.fullmatch(r"(?:的|总数|数量|数目|总计|数|是|为|有|\s)*", core[m.end():ask.start()]):
                return label, noun
    # Other simple counts can still use the same noun in the source language.
    match = re.match(r"\s+([a-z]{3,}s)\b|(?:个|名|份|台|项|条)([\u3400-\u9fff]{2,8})$", core[ask.end():], re.I)
    if match:
        label = match[1] or match[2]
        if is_physical_unit(label):
            return None
        return label, r"\b" + re.escape(label) + r"\b" if match[1] else re.escape(label)
    return None


def _context(core, noun):
    rest = re.sub(noun, " ", _ASK.sub(" ", core), flags=re.I)
    rest = _FILLER_ZH.sub(" ", rest.casefold())
    return set(re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*|[\u3400-\u9fff]+", rest)) - _FILLER_EN


def _mentions(text, term):
    if term.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text, re.I) is not None
    return term in text


def count_question(question):
    """Recognize a single count request, allowing a separate request for a citation."""
    clauses = [p.strip() for p in re.split(r"[?？。!！；;\n]+|[.](?:\s+|$)|[,，]\s*(?=请|并请|please\b|cite\b|give\b|provide\b)",
                                           question, flags=re.I) if p.strip()]
    core = next((p for p in clauses if _ASK.search(p)), "")
    ask = _ASK.search(core)
    if not ask:
        return None
    target = _target(core, ask)
    if (not target or len(_ASK.findall(core)) != 1
            or re.search(r"\band (?:why|how|what|compare|explain)\b|并(?:比较|分析|说明|解释)|以及原因", core, re.I)
            or any(p != core and not _EVIDENCE_INSTRUCTION.fullmatch(p) for p in clauses)):
        return None
    return CountQuestion(core, *target)


def _matches_scope(quote, match, context, title, *, reviewed=False):
    # Look for the owner of the count, rather than an entity merely mentioned elsewhere.
    before, after = quote[:match.start()], quote[match.end():]
    if match.lastgroup == "before" and not reviewed and not _COUNT_VERB.search(before):
        return False
    if re.search(r"^\s*with\s*$", before, re.I) and "," in after:
        owner = after.split(",", 1)[1].lstrip()
    else:
        owner = re.split(r"[,，;；]|\b(?:whereas|but|which|while)\b", before, flags=re.I)[-1].strip()
    if _SELF.match(owner):
        owner += " " + title
    return all(_mentions(owner, term) for term in context)


COUNT_REVIEW = (
    'If a complete original sentence states the count for the requested object and scope, return '
    'count_evidence as {source:"exact passage ID",quote:"the full literal sentence",value:"digits"}. '
    'Exclude counts of subsets, errors, or different entities. Omit the object if the source does not answer.'
)


def check_cited_value(target, numeric, citations, papers, windows, review=None):
    """Use the same counted object and scope for formatted answers and ordinary chat."""
    passages = []
    for cite in citations:
        paper = papers[cite["paper_id"]]
        window = windows[cite["window_id"]]
        lo, hi = cite["context_start"], cite["context_end"]
        if lo < window["start"] or hi > window["end"]:
            continue
        original = paper["text"]
        passages.append(dict(text=original[lo:hi], char_start=lo, begins_at_boundary=True,
                             ends_mid_token=hi < len(original) and original[hi].isalnum(),
                             chunk_id=cite["window_id"], title=paper["title"],
                             url=paper.get("url"), access_level=paper["access_level"]))
    result = answer_count(target, passages, review)
    if result.get("value") != numeric["count_value"]:
        return dict(status="unverified", value=numeric["value"], reason="count_object_or_scope")
    proof = result["claims"][0]["evidence"][0]
    cite = next(c for c in citations if c["window_id"] == proof["chunk_id"] and
                proof["quote"] in papers[c["paper_id"]]["text"][c["context_start"]:c["context_end"]])
    return {**numeric, "source": cite.get("evidence_id") or cite["source"],
            "start": cite["start"], "end": cite["end"], "count_evidence": proof}


def answer_count(target, hits, review=None):
    """Read a count only when the same object, scope and value have literal evidence."""
    core, label, noun = target.core, target.label, target.noun
    context = _context(core, noun)
    gap = f"尚缺直接写明所问{label}数量的原句。"
    unresolved = {"text": gap, "gap": gap, "claims": []}
    # Match the counted noun, not just any number in the sentence (years, percentages, etc.).
    before = rf"(?P<before>{_COUNT})\s*(?:[个道项次名份篇条]\s*)?{_MODIFIERS}(?:{noun})"
    after = (rf"(?:{noun})\s*(?:(?:的)?(?:总数|数量|数目|数)\s*(?:是|为|达)|(?:共计|合计)|"
             rf"(?:count|total)\s+(?:is|was)|(?:numbered|totalled|totaled))\s*(?P<after>{_COUNT})(?!\s*%)")
    number_of = rf"\b(?:number|count) of (?:{noun})\s+(?:is|was)\s+(?P<number_of>{_COUNT})(?!\s*%)"
    binding = re.compile("|".join((before, after, number_of)), re.I)
    found = {}
    reviewed = {}
    review = review if isinstance(review, dict) else {}
    for hit in hits:
        if hit.get("access_level") not in {"abstract", "fulltext"}:
            continue
        for _, quote in source_sentences(hit, min_length=5):
            if quote.endswith(("?", "？")) or _UNCERTAIN.search(quote):
                continue
            if _SUBSET.search(quote) and not _SUBSET.search(core):
                continue
            for match in binding.finditer(quote):
                token = match[match.lastgroup].replace(",", "").casefold()
                if token in SMALL_COUNTS and _COMPOUND_WORD.search(quote[:match.start(match.lastgroup)]):
                    continue
                value = str(SMALL_COUNTS.get(token, token))
                title = hit.get("title") or ""
                if _matches_scope(quote, match, context, title):
                    found.setdefault(value, (hit, quote))
                elif (review.get("source") == hit["chunk_id"] and review.get("quote") == quote
                      and str(review.get("value", "")).replace(",", "") == value
                      and _matches_scope(quote, match, context, title, reviewed=True)):
                    reviewed.setdefault(value, (hit, quote))
    found = {**reviewed, **found}
    if len(found) != 1:
        if found:
            gap = f"原文给出了不同的{label}数量，尚不能确定所问范围对应的唯一数值。"
            return {"text": gap, "gap": gap, "claims": []}
        return unresolved
    value, (hit, quote) = next(iter(found.items()))
    statement = f"{label}数量为 {value}。" if re.search(r"[\u3400-\u9fff]", core) else f"The reported count is {value}."
    evidence = {"chunk_id": hit["chunk_id"], "quote": quote}
    reference = evidence_reference(hit["chunk_id"], hit.get("url"))
    return {"text": f"{statement}\n\n{quote} {reference}", "gap": "", "value": value,
            "claims": [{"statement": statement, "evidence": [evidence]}]}
