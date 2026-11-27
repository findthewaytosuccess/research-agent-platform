"""Rank authorized raw messages, diversify by session, and return verifiable original spans."""

import json
import math
import re
from collections import Counter, defaultdict

_STOP = set(
    "a an the and or of to with from in on it this that what when where which who why how my i me do did does is are was were as at for had have has be can could would you your previous history dialogue following answer question information say if contain according based tell please about current date session source".split()
)
_WORD = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*|[\u3400-\u9fff]+", re.I)
_SENTENCE = re.compile(r"[^。！？!?\n]+?(?:[。！？!?]+|\.(?=\s|$)|\n|$)", re.S)


def tokens(text):
    result = []
    for token in _WORD.findall(text.casefold()):
        if "\u3400" <= token[0] <= "\u9fff":
            result.extend(token[i : i + 2] for i in range(max(1, len(token) - 1)))
        elif token not in _STOP:
            # Match plurals without equating acronyms with unrelated word stems.
            result.append(
                token[:-1]
                if len(token) > 4
                and token.endswith("s")
                and not token.endswith(("ss", "us", "is"))
                else token
            )
    return result


def topic(query):
    lines = [s.strip() for s in query.splitlines() if s.strip()]
    if len(lines) > 1 and lines[-1].endswith(("?", "？")):
        return lines[-1]
    return query


def cutoff(query):
    from datetime import date

    found = re.search(
        r"(?:\bas of|current question date\s*:|截至|截止(?:到)?)\s*(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})",
        query,
        re.I,
    )
    if found:
        try:
            return date(*(int(x) for x in found.groups())).isoformat()
        except ValueError:
            return None
    return None


def session(row):
    metadata = json.loads(row["metadata_json"])
    # Earlier imports retained source dates in the original turn, not in chat placement.
    stamp = re.match(r"^\[source session date:\s*([^\]]{1,64})\]", row["content"], re.I)
    return str(
        metadata.get("source_session_id")
        or (stamp[1] if stamp else row["created_at"][:10])
    )


def passage(text, weights, limit):
    if len(text) <= limit:
        return text, 0
    spans = [m.span() for m in _SENTENCE.finditer(text) if m.group().strip()]
    if not spans:
        return text[:limit], 0

    def quality(span):
        section = text[span[0] : span[1]]
        return sum(weights.get(t, 0) for t in set(tokens(section))) / (
            1 + math.log1p(len(section) / 350)
        )

    best = max(range(len(spans)), key=lambda i: quality(spans[i]))
    start, end = spans[best]
    if end - start > limit:
        hits = [
            (weights.get(t, 0), text.casefold().find(t, start, end)) for t in weights
        ]
        matches = [(w, p) for w, p in hits if p >= 0]
        pos = max(matches)[1] if matches else start
        start = max(start, min(end - limit, pos - limit // 3))
        return text[start : start + limit], start
    left, right = best - 1, best + 1
    while True:
        earlier = left >= 0 and end - spans[left][0] <= limit
        later = right < len(spans) and spans[right][1] - start <= limit
        if not earlier and not later:
            break
        if later and (not earlier or quality(spans[right]) >= quality(spans[left])):
            end = spans[right][1]
            right += 1
        else:
            start = spans[left][0]
            left -= 1
    return text[start:end], start


def select(rows, query, limit, allow_unmatched=False):
    """Use message-level term rarity and session coverage. Labels and answers are never inputs."""
    q = topic(query)
    terms = set(tokens(q))
    records = []
    df = Counter()
    groups = defaultdict(set)
    for row in rows:
        words = tokens(row["content"])
        found = Counter(w for w in words if w in terms)
        df.update(found.keys())
        group = session(row)
        groups[group].update(found)
        records.append((row, group, found, len(words)))
    weights = {
        t: math.log1p((len(records) - df[t] + 0.5) / (df[t] + 0.5)) for t in terms
    }
    average = sum(r[3] for r in records) / max(len(records), 1) or 1
    first_person = bool(re.search(r"\b(?:I|my|me)\b|我", q, re.I))
    ranked = []
    for row, group, found, length in records:
        if not found and not allow_unmatched:
            continue
        score = sum(
            weights[t] * tf * 2.2 / (tf + 1.2 * (0.4 + 0.6 * length / average))
            for t, tf in found.items()
        )
        score += 0.25 * sum(weights[t] for t in groups[group]) if found else 0
        if first_person and row["role"] == "user":
            score *= 1.24
        ranked.append((score, row, group))
    ranked.sort(
        key=lambda hit: (hit[0], hit[1]["created_at"], hit[1]["sequence"]), reverse=True
    )
    elite = (
        [hit for hit in ranked if hit[0] > 0 and hit[0] >= ranked[0][0] * 0.62]
        if ranked
        else []
    )
    current = re.search(
        r"\b(?:now|latest|currently|last|most recent|updated)\b|现在|目前|最新", q, re.I
    )
    past = re.search(
        r"\b(?:originally|initially|first|original)\b|最初|一开始", q, re.I
    )
    preferred = []
    if elite and (current or past):
        preferred = [
            sorted(
                elite,
                key=lambda h: (h[1]["created_at"], h[1]["sequence"]),
                reverse=not bool(past),
            )[0]
        ]
    chosen = []
    used = set()
    counts = Counter()
    for cap in (2, limit):
        for score, row, group in preferred + ranked:
            if row["id"] in used or counts[group] >= cap:
                continue
            chosen.append((row, weights, group))
            used.add(row["id"])
            counts[group] += 1
            if len(chosen) >= limit:
                return chosen
    return chosen
