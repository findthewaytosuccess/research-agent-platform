"""Field-directed historical reads with date, provenance and host-computed numeric operations."""

import calendar
from datetime import date, timedelta
from decimal import Decimal
import re
from .source_spans import locate
from .memory_retrieval import cutoff, topic

_NUMS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()


def numbers(text):
    values = {
        Decimal(x.replace(",", ""))
        for x in re.findall(r"(?<![\w.])[+-]?\d+(?:,\d{3})*(?:\.\d+)?", text)
    }
    return values | {
        Decimal(i)
        for i, v in enumerate(_NUMS)
        if re.search(r"\b" + v + r"\b", text, re.I)
    }


def requested(question):
    q = topic(question)
    if re.search(r"recommend|suggest|推荐|建议", q, re.I) and not re.search(
        r"you (?:previously |once )?(?:recommended|suggested)|what (?:did|was)|earlier recommendation|以前推荐|之前推荐",
        q,
        re.I,
    ):
        return "recommendation"
    if re.search(r"percent|percentage|proportion|fraction|占比|百分比", q, re.I):
        return "ratio"
    if re.search(
        r"how old.+(?:when|born)|difference in age|older than|年龄差|出生时", q, re.I
    ):
        return "difference"
    if re.search(r"how many times|how often|多少次|几次", q, re.I):
        return "count"
    if re.search(r"(?:past|last|previous) weekend|上周末|上个周末", q, re.I):
        return "weekend"
    if re.search(
        r"amount|how much|newest|most recent|originally|initially|updated|最新|原先|金额",
        q,
        re.I,
    ):
        return "value"
    return None


def weekend(as_of):
    # Weekdays use the just-ended weekend. On a weekend, 'last weekend' is the preceding complete one.
    end = as_of - timedelta(days=(as_of.weekday() + 1) % 7 or 7)
    return end - timedelta(days=1), end


def event_day(stated, quote, recorded):
    """Resolve an explicit date or a relative expression against the recording, never the host clock."""
    try:
        stamp = date.fromisoformat(recorded[:10])
    except (TypeError, ValueError):
        return None
    quoted = quote.lower()
    ago = re.search(
        r"\b(\d+|one|two|three|four|five|six|seven) (days?|weeks?) ago\b", quoted
    )
    if ago:
        n = int(ago[1]) if ago[1].isdigit() else _NUMS.index(ago[1])
        return stamp - timedelta(days=n * (7 if ago[2].startswith("week") else 1))
    if "yesterday" in quoted or "昨天" in quoted:
        return stamp - timedelta(days=1)
    if re.search(r"\btoday\b|今天", quoted):
        return stamp
    explicit = re.search(r"\b(20\d\d)[-/](\d{1,2})[-/](\d{1,2})\b", quote)
    if explicit:
        try:
            return date(*(int(x) for x in explicit.groups()))
        except ValueError:
            return None
    for month in range(1, 13):
        m = re.search(
            r"\b(?:"
            + calendar.month_name[month]
            + "|"
            + calendar.month_abbr[month]
            + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,? (20\d\d))?",
            quote,
            re.I,
        )
        if m:
            try:
                return date(int(m[2] or stamp.year), month, int(m[1]))
            except ValueError:
                return None
    for i, day in enumerate(calendar.day_name):
        if re.search(r"(?:last |past |on |this )" + day, quote, re.I):
            delta = (stamp.weekday() - i) % 7
            if delta == 0 and re.search("last " + day, quote, re.I):
                delta = 7
            return stamp - timedelta(days=delta)
    try:
        v = date.fromisoformat(str(stated))
    except ValueError:
        return None
    if (
        re.search(r"(?:past|last) weekend", quoted)
        and weekend(stamp)[0] <= v <= weekend(stamp)[1]
    ):
        return v
    return None


def age_at_birth(memory, chat, pack, before, asof):
    """Resolve two distinct, contemporaneously reported ages; never substitute a guessed birth year."""
    match = re.search(
        r"how old was I when ([A-Z][\w'-]*(?: [A-Z][\w'-]*)?) was born",
        topic(pack["current"]),
        re.I,
    )
    if not match:
        return None
    person = re.escape(match[1])
    patterns = {
        "speaker": r"\bI\s+(?:just\s+|recently\s+)?turned\s+(\d{1,3})\b|\bI(?:'m| am)\s+(\d{1,3})\s*(?:years? old|[- ]year[- ]old)",
        "other": rf"\b{person}\b(?:,\s*who)?\s+(?:is|was|turned|just turned)\s+(\d{{1,3}})\b|\b(?:as\s+)?a[n]?\s+(\d{{1,3}})[ -]year[ -]old,?\s+{person}\b",
    }
    found = {"speaker": [], "other": []}
    for row in memory.field_index(
        chat, pack["active"]["version"], before, asof, include_assistant=True
    ):
        for key, pattern in patterns.items():
            if key == "speaker" and row["role"] != "user":
                continue
            for m in re.finditer(pattern, row["text"], re.I):
                val = int(next(g for g in m.groups() if g is not None))
                if val > 120 or re.search(
                    r"\b(?:if|suppose|imagine)\s*$",
                    row["text"][max(0, m.start() - 18) : m.start()],
                    re.I,
                ):
                    continue
                found[key].append(
                    dict(
                        message_id=row["message_id"],
                        time=row["time"],
                        role=row["role"],
                        start=m.start() + row["start"],
                        end=m.end() + row["start"],
                        quote=m[0],
                        value=val,
                        entity="user" if key == "speaker" else match[1],
                    )
                )
    if not all(found.values()):
        return None
    left, right = (
        max(found[k], key=lambda x: (x["time"], x["role"] == "user"))
        for k in ("speaker", "other")
    )
    if (
        abs(
            (
                date.fromisoformat(left["time"][:10])
                - date.fromisoformat(right["time"][:10])
            ).days
        )
        > 90
    ):
        return None
    if any(
        len({x["value"] for x in found[k] if x["time"][:10] == item["time"][:10]}) > 1
        for k, item in (("speaker", left), ("other", right))
    ):
        return None
    value = left["value"] - right["value"]
    if value < 0:
        return None
    reply = f"{value} years, based on the reported ages {left['value']} and {right['value']}."
    refs = [left, right]
    ids = [x["message_id"] for x in refs]
    reply += "\n\n" + " · ".join(
        f"[原文 {n}](/?chat={chat}#message-{mid})" for n, mid in enumerate(ids, 1)
    )
    return reply, dict(
        stance="answered",
        sources=refs,
        read_message_ids=ids,
        read_rounds=1,
        field_plan={"operation": "age_at_birth", "fields": ["speaker", "other"]},
        calculation=dict(
            operation="difference",
            left=left["value"],
            right=right["value"],
            result=value,
        ),
    )


def new_suggestion(question, chat, plan, data, coverage, model):
    user = [v for v in data if v["role"] == "user"]
    if not user:
        return None
    result = model.call(
        "memory.preference_application",
        "Give a NEW, concrete suggestion based on original user-stated interests. Return {suggestion,why,preference_ids:[one-based integers],gap}. "
        "Select ONLY actual user preference evidence; the suggested item need not have appeared anywhere in the history. Match stated platform, genre, style, exclusions and examples. "
        "For scholarly topics give specific suitable research venues or reading directions. Do not invent a current publication or assert present availability without a source. Return an empty list only if no relevant user preference is present.",
        dict(
            question=topic(question),
            user_preferences=[
                {"id": i + 1, "text": v["text"]} for i, v in enumerate(user)
            ],
        ),
        850,
    )
    chosen = result.get("preference_ids") if isinstance(result, dict) else None
    if (
        not isinstance(chosen, list)
        or not chosen
        or not all(type(i) is int and 1 <= i <= len(user) for i in chosen)
    ):
        return None
    suggestion = str(result.get("suggestion") or "").strip()
    why = str(result.get("why") or "").strip()
    if not suggestion or not why:
        return None
    refs = []
    for i in dict.fromkeys(chosen):
        row = user[i - 1]
        refs.append(
            dict(
                message_id=row["message_id"],
                quote=row["text"],
                time=row["time"],
                role="user",
                start=row["start"],
                end=row["start"] + len(row["text"]),
            )
        )
    ids = [v["message_id"] for v in refs]
    answer = (
        suggestion
        + "\n\n"
        + why
        + "\n\n"
        + " · ".join(
            f"[偏好原文 {n}](/?chat={chat}#message-{mid})"
            for n, mid in enumerate(ids, 1)
        )
    )
    return answer, dict(
        stance="answered",
        sources=refs,
        suggestion=suggestion,
        rationale=why,
        read_message_ids=[v["message_id"] for v in data],
        field_plan=plan,
        field_coverage=coverage,
        read_rounds=1,
    )


def plan_reads(memory, chat, pack, ids, model, before_mid, kind):
    question = pack["current"]
    asof = cutoff(question)
    before = None
    if before_mid:
        with memory.db() as db:
            origin = db.execute(
                "SELECT sequence FROM messages WHERE id=? AND chat_id=?",
                (before_mid, chat),
            ).fetchone()
            if not origin:
                return None
            before = origin[0]
    if kind == "difference":
        grounded = age_at_birth(memory, chat, pack, before, asof)
        if grounded:
            return grounded
    previews = []
    if kind == "recommendation":
        hints = memory.field_index(
            chat, pack["active"]["version"], before, asof, preferences=True
        )
        from .rag import _tokens

        tokens = set(_tokens(topic(question)))

        def relevant(row):
            return len(tokens.intersection(_tokens(row["text"])))

        previews = sorted(hints, key=lambda row: (-relevant(row), row["message_id"]))[
            :65
        ]
    plan = model.call(
        "memory.field_plan",
        "Plan searches of conversation history. Return {fields:[{name,query,role:user|assistant|either}],entity,window_days:integer or null}. "
        "For ratio retrieve numerator and denominator separately; for difference retrieve both quantities. For updates use both earlier and later terms about the same entity. "
        "For recommendations also return source_hints:[IDs of relevant preference_index cues]. Expand searches using the substance of these actual cues. For counts search actions, products and synonyms. No guessed values.",
        dict(
            question=topic(question),
            operation=kind,
            preference_index=[
                dict(id=v["message_id"], cue=v["text"]) for v in previews
            ],
        ),
        750,
    )
    fields = plan.get("fields") if isinstance(plan, dict) else None
    if not isinstance(fields, list) or not fields:
        return None
    fields = [
        f
        for f in fields
        if isinstance(f, dict)
        and isinstance(f.get("query"), str)
        and f["query"].strip()
        and isinstance(f.get("name"), str)
    ][:4]
    if not fields:
        return None
    rows = {}
    coverage = {}

    def append(row):
        rows.setdefault(row["message_id"], row)

    known_hints = {x["message_id"] for x in previews}
    for mid in (plan.get("source_hints") or [])[:8]:
        if isinstance(mid, str) and mid in known_hints:
            for v in memory.recall(
                chat,
                question,
                mid=mid,
                limit=1,
                before_sequence=before,
                current_version=pack["active"]["version"],
                span_size=2100,
            ):
                append(v)
    if kind == "count":
        days = plan.get("window_days")
        since = (
            (date.fromisoformat(asof) - timedelta(days=days)).isoformat()
            if asof and type(days) is int and 0 < days <= 3650
            else None
        )
        eligible = memory.field_index(
            chat, pack["active"]["version"], before, asof, since=since
        )
        batch = []
        size = 0
        scanned = 0
        hits = []

        def screen():
            if not batch:
                return True
            if hasattr(model, "available_calls") and model.available_calls() < 2:
                return False
            res = model.call(
                "memory.event_screen",
                'Screen every supplied original user turn for mentions of the target event, including repetitions, cancellations and uncertain dates. Return {"positions":[distinct one-based integers]}. Include possible matches; leave precise counting to the next step.',
                dict(
                    question=topic(question),
                    source_records=[[n, v["text"]] for n, v in enumerate(batch, 1)],
                ),
                900,
            )
            chosen = res.get("positions")
            if not isinstance(chosen, list) or not all(
                type(n) is int and 1 <= n <= len(batch) for n in chosen
            ):
                return False
            for n in dict.fromkeys(chosen):
                hits.append(batch[n - 1])
            return True

        for v in eligible:
            cost = len(v["text"].encode()) + 35
            if size + cost > 32000 and batch:
                if not screen():
                    break
                scanned += len(batch)
                batch = []
                size = 0
            if cost > 32000:
                break
            batch.append(v)
            size += cost
        else:
            if screen():
                scanned += len(batch)
        for v in hits:
            append(v)
        coverage["event_sweep"] = dict(
            scanned=scanned,
            eligible=len(eligible),
            hits=[v["message_id"] for v in hits],
            truncated=scanned < len(eligible),
        )
    for f in fields:
        found = memory.recall(
            chat,
            f["query"][:450],
            limit=13 if kind == "count" else 7,
            current_version=pack["active"]["version"],
            before_sequence=before,
            until=asof + "T23:59:59.999999Z" if asof else None,
            span_size=1450,
        )
        found.sort(
            key=lambda r: r["role"] != f.get("role")
            if f.get("role") in {"user", "assistant"}
            else False
        )
        n = 12 if kind == "count" else 4
        coverage[f["name"]] = dict(
            query=f["query"],
            hits=[v["message_id"] for v in found[:n]],
            truncated=len(found) > n,
        )
        for row in found[:n]:
            append(row)
    for mid in ids:
        if mid not in rows:
            for r in memory.recall(
                chat,
                question,
                mid=mid,
                limit=1,
                current_version=pack["active"]["version"],
                before_sequence=before,
                span_size=1450,
            ):
                append(r)
    if not rows:
        return None
    data = []
    used = 0
    for row in rows.values():
        cost = len(row["text"].encode()) + 200
        if used + cost > 26000:
            continue
        data.append(
            {k: row[k] for k in ("message_id", "time", "role", "text", "start")}
        )
        used += cost
    context = dict(
        scientific_question=topic(question),
        question_date=asof,
        operation=kind,
        required_fields=[f["name"] for f in fields],
        messages=data,
    )
    if kind == "recommendation":
        suggestion = new_suggestion(question, chat, plan, data, coverage, model)
        if suggestion:
            return suggestion
    result = (
        {"stance": "partial", "fields": [], "events": []}
        if kind == "count" and coverage.get("event_sweep", {}).get("hits")
        else model.call(
            "memory.resolve_fields",
            "Answer from the original turns. Questions about preferences ask for NEW suggestions unless they ask for earlier advice. "
            "In recommendation mode cite user preferences and give a separate specific suggestion grounded in them. Avoid unverifiable current availability. "
            "Return {answer,stance:answered|partial|abstained,entity,fields:[{name,entity,value,unit,occurred_on,message_id,quote}],events:[{key,entity,occurred_on,status:completed|planned|cancelled,message_id,quote}],"
            "numerator:field name,denominator:field name,left:field name,right:field name,target_attribute:field name,coverage_complete:boolean,gap}. "
            "Quote exactly including the number and subject. For counts list each distinct past event separately, even when described together; resolve relative time from its message. "
            "Include each distinct completed occurrence, including multiple events narrated together. Include date wording in each exact quote. Resolve dates using its message date. "
            "A scoped search can support the number of matching recorded events. Do not turn a partial list into a lifetime total. For updates collect earlier and newer values of the same entity and attribute, including superseded values. Never use current host date.",
            context,
            1800,
        )
    )
    if kind in {"difference", "ratio"}:
        answer, proof = bind(question, kind, plan, result, data, coverage, chat) or (
            "",
            {},
        )
        if proof.get("calculation"):
            return answer, proof
        if not hasattr(model, "available_calls") or model.available_calls() > 0:
            repaired = model.call(
                "memory.bind_operands",
                "Find two directly REPORTED numeric operands, not a computed answer. For ages seek the current ages of both people, not the age difference or guessed birth years. "
                "Return {left:{message_id,quote,value,unit},right:{message_id,quote,value,unit}}. Each value must occur literally in its own original quote. "
                "For a percentage, left is the numerator and right its matching denominator. State no answer if either operand is unavailable.",
                context,
                650,
            )
            if isinstance(repaired, dict) and all(
                isinstance(repaired.get(k), dict) for k in ("left", "right")
            ):
                result = {
                    **result,
                    "fields": [{**repaired[k], "name": k} for k in ("left", "right")],
                    "left": "left",
                    "right": "right",
                    "numerator": "left",
                    "denominator": "right",
                    "stance": "answered",
                }
    if (
        kind == "count"
        and coverage.get("event_sweep", {}).get("hits")
        and (not hasattr(model, "available_calls") or model.available_calls() > 0)
    ):
        candidates = [
            v for v in data if v["message_id"] in coverage["event_sweep"]["hits"]
        ]
        extraction = model.call(
            "memory.event_register",
            "Review every candidate in order, including multiple mentions of the same occurrence. Return {rows:[{position:one-based integer,events:[{key,entity,status:completed|planned|cancelled,occurred_on,quote}]}]}. "
            "Supply a row for EVERY candidate; an empty events list is valid for irrelevant text. Quote actual past activity with its temporal wording. Include repeated mentions even when an earlier mention lacks a date. "
            "Use the same normalized key for the same episode; different episodes on different dates are distinct. A calendar weekend may be left as a weekend interval, without guessing its day.",
            dict(
                question=topic(question),
                records=[
                    [i + 1, v["time"], v["text"]] for i, v in enumerate(candidates)
                ],
            ),
            1800,
        )
        answer_rows = extraction.get("rows") if isinstance(extraction, dict) else None
        if isinstance(answer_rows, list) and all(
            isinstance(v, dict)
            and type(v.get("position")) is int
            and isinstance(v.get("events"), list)
            for v in answer_rows
        ):
            positions = [v["position"] for v in answer_rows]
            if sorted(positions) == list(range(1, len(candidates) + 1)):
                events = [
                    {**ev, "message_id": candidates[v["position"] - 1]["message_id"]}
                    for v in answer_rows
                    for ev in v["events"]
                    if isinstance(ev, dict)
                ]
                result = {
                    **result,
                    "events": events,
                    "coverage_complete": True,
                    "stance": "answered",
                }
                coverage["event_sweep"]["classified"] = len(candidates)
    return bind(question, kind, plan, result, data, coverage, chat)


def bind(question, kind, plan, r, data, coverage, chat):
    by = {x["message_id"]: x for x in data}

    def bound(item):
        if not isinstance(item, dict) or not isinstance(item.get("message_id"), str):
            return None
        row = by.get(item["message_id"])
        if not row:
            return None
        span = locate(row["text"], item.get("quote", ""))
        if not span:
            return None
        a, b = span
        raw = row["text"][a:b]
        return {
            **item,
            "quote": raw,
            "start": row["start"] + a,
            "end": row["start"] + b,
            "time": row["time"],
            "role": row["role"],
        }

    facts = [v for x in (r.get("fields") or []) if (v := bound(x))]
    events = [v for x in (r.get("events") or []) if (v := bound(x))]
    stance = r.get("stance")
    reply = str(r.get("answer") or "").strip()
    refs = facts + events
    if not refs or stance not in {"answered", "partial", "abstained"}:
        if kind in {"count", "ratio", "difference", "weekend", "recommendation"}:
            message = (
                "尚未定位足以支持建议的偏好原文。"
                if kind == "recommendation"
                else "The required fields or dated events could not be verified in the available records."
            )
            return message, dict(
                stance="abstained",
                sources=[],
                read_message_ids=list(by),
                field_plan=plan,
                field_coverage=coverage,
                read_rounds=1,
            )
        return None
    asof = cutoff(question)

    def numeric(f):
        try:
            v = Decimal(str(f.get("value")).replace(",", "").strip("$€£% "))
        except Exception:
            return None
        return v if v.is_finite() and v in numbers(f["quote"]) else None

    calculation = None
    if kind in {"ratio", "difference"}:

        def field(key):
            return next(
                (
                    x
                    for x in facts
                    if x.get("name") == r.get(key) and numeric(x) is not None
                ),
                None,
            )

        left = field("numerator" if kind == "ratio" else "left")
        right = field("denominator" if kind == "ratio" else "right")
        if (
            left
            and right
            and (left["message_id"], left["start"], left["end"], numeric(left))
            != (right["message_id"], right["start"], right["end"], numeric(right))
            and (kind != "ratio" or numeric(right) != 0)
        ):
            val = (
                100 * numeric(left) / numeric(right)
                if kind == "ratio"
                else abs(numeric(left) - numeric(right))
            )
            calculation = dict(
                operation=kind,
                left=str(numeric(left)),
                right=str(numeric(right)),
                result=str(val),
            )
            reply = f"{val:f}" + (
                "%" if kind == "ratio" else " " + str(left.get("unit") or "").strip()
            )
            stance = "answered"
            refs = [left, right]
        else:
            stance = "partial"
            reply = str(
                r.get("gap")
                or "A required numerical field or its denominator is missing."
            )
    elif kind == "value":
        items = [
            x
            for x in facts
            if numeric(x) is not None
            and x.get("entity") == r.get("entity")
            and x.get("name") == r.get("target_attribute")
        ]
        if items:
            initial = bool(
                re.search(r"originally|initially|最初", topic(question), re.I)
            )
            items.sort(
                key=lambda x: (
                    str(
                        event_day(x.get("occurred_on"), x["quote"], x["time"])
                        or x["time"][:10]
                    ),
                    x["time"],
                )
            )
            valid = [
                x
                for x in items
                if not asof
                or str(
                    event_day(x.get("occurred_on"), x["quote"], x["time"])
                    or x["time"][:10]
                )
                <= asof
            ]
            if valid:
                chosen = valid[0] if initial else valid[-1]
                reply = f"{numeric(chosen):f} {chosen.get('unit') or ''}".strip()
                stance = "answered"
                refs = [chosen]
                calculation = dict(
                    operation="as_of",
                    superseded=[x["message_id"] for x in valid if x != chosen],
                    as_of=asof,
                )
    elif kind in {"count", "weekend"}:
        dated = {}
        window = None
        days = plan.get("window_days")
        if asof:
            anchor = date.fromisoformat(asof)
            if kind == "weekend":
                window = weekend(anchor)
            elif type(days) is int and 0 < days <= 3650:
                window = (anchor - timedelta(days=days), anchor)
        unresolved_keys = set()
        planned_in_window = []
        unknown = False
        for event in sorted(events, key=lambda v: v["time"]):
            day = event_day(event.get("occurred_on"), event["quote"], event["time"])
            event_key = (
                str(event.get("key") or event.get("entity") or "").strip().casefold()
            )
            if (
                kind == "weekend"
                and window
                and window[0].isoformat() <= event["time"][:10] <= window[1].isoformat()
                and event.get("status") == "planned"
                and str(event.get("entity") or "?").casefold()
                in event["quote"].casefold()
            ):
                planned_in_window.append(event)
            if re.search(r"(?:past|last) weekend|上周末", event["quote"], re.I):
                interval = weekend(date.fromisoformat(event["time"][:10]))
                if window and not (
                    window[0] <= interval[0] and interval[1] <= window[1]
                ):
                    continue
                day = interval[0]
                event = {**event, "date_interval": [d.isoformat() for d in interval]}
            if not day:
                if event.get("status") == "completed":
                    unresolved_keys.add(event_key)
                continue
            if (window and not window[0] <= day <= window[1]) or (
                asof and str(day) > asof
            ):
                continue
            key = (
                str(day),
                str(event.get("key") or event.get("entity")).strip().casefold(),
            )
            if event.get("status") == "cancelled":
                dated.pop(key, None)
            elif event.get("status") == "completed":
                if re.search(
                    r"\b(?:I will|I plan to|I hope to|going to|next weekend)\b|打算|计划将",
                    event["quote"],
                    re.I,
                ) and not re.search(
                    r"\b(?:yesterday|last|I did|I had|already)\b|已经",
                    event["quote"],
                    re.I,
                ):
                    continue
                if (
                    kind == "weekend"
                    and str(event.get("entity", "")).casefold()
                    not in event["quote"].casefold()
                ):
                    unknown = True
                    continue
                dated[key] = event
        if kind == "count":
            unresolved_keys -= {k[1] for k in dated}
            unknown = (
                unknown
                or bool(unresolved_keys)
                or len(events) < len(r.get("events") or [])
            )
            sweep = coverage.get("event_sweep", {})
            complete = bool(
                r.get("coverage_complete") is True
                and not unknown
                and sweep
                and not sweep["truncated"]
                and set(sweep["hits"]) <= set(by)
                and stance == "answered"
            )
            if dated:
                stance = "answered" if complete else "partial"
                reply = (
                    str(len(dated))
                    if complete
                    else f"At least {len(dated)} confirmed in the available records."
                )
                calculation = dict(
                    operation="count",
                    events=[
                        dict(day=k[0], event=k[1], message_id=v["message_id"])
                        for k, v in dated.items()
                    ],
                    complete=complete,
                )
                refs = list(dated.values())
            else:
                stance = "abstained"
                reply = "The available history does not establish a matching completed event."
        elif dated:
            refs = list(dated.values())
            names = list(dict.fromkeys(str(x.get("entity") or "") for x in refs))
            reply = ", ".join(names)
            stance = "answered" if len(names) == 1 else "partial"
        else:
            stance = "partial"
            if planned_in_window:
                refs = planned_in_window
                reply = (
                    "The weekend conversation concerned "
                    + ", ".join(dict.fromkeys(v["entity"] for v in refs))
                    + ". The record describes a planned service; completion is unconfirmed."
                )
            else:
                reply = "The cited events do not establish which entity matched the requested weekend."
    elif kind == "recommendation":
        refs = [v for v in facts if v["role"] == "user"]
        if not refs:
            return "推荐所需的用户偏好尚未在原话中核实。", dict(
                stance="abstained",
                sources=[],
                read_message_ids=list(by),
                field_plan=plan,
                field_coverage=coverage,
                read_rounds=1,
            )
    if stance == "abstained":
        reply = str(r.get("gap") or reply or "Insufficient historical evidence.")
    if not reply:
        return None
    mids = list(dict.fromkeys(x["message_id"] for x in refs))
    if mids and stance != "abstained":
        reply += "\n\n" + " · ".join(
            f"[原文 {n}](/?chat={chat}#message-{mid})" for n, mid in enumerate(mids, 1)
        )
    return reply, dict(
        stance=stance,
        sources=refs,
        read_message_ids=list(by),
        read_rounds=1,
        field_plan=plan,
        field_coverage=coverage,
        calculation=calculation,
    )
