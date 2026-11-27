"""Compile supported numerical constraints from the exact frozen user clauses."""

import re


def table_slice(request):
    """Only bind one explicit, positive first/last row selection in the current turn."""
    import re

    pattern = r"(最初|开头|最前|前|末尾|最后|末|后)\s*([0-9]{1,2}|[一二两三四五六七八九十]+)\s*行"
    hits = list(re.finditer(pattern, request))
    if len(hits) != 1 or re.search(
        r"不要(?:再|读取|选择|看)*.{0,3}" + pattern, request
    ):
        return {}
    end, raw = hits[0].groups()
    digit = {v: i for i, v in enumerate("零一二三四五六七八九")}
    digit["两"] = 2
    if raw.isdigit():
        n = int(raw)
    elif "十" in raw:
        a, b = raw.split("十", 1)
        n = digit.get(a, 1) * 10 + digit.get(b, 0)
    else:
        n = digit.get(raw, 0)
    return (
        {
            "end": "first" if end in ("最初", "开头", "最前", "前") else "last",
            "count": n,
        }
        if 1 <= n <= 60
        else {}
    )


_DIGITS = "零一二三四五六七八九"
_NUM = r"(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百]+)"
_RATIO = re.compile(rf"百分之({_NUM})|({_NUM})\s*成|({_NUM})\s*[%％]|(-?\d*\.\d+)", re.I)
_SPLIT_FIELD = r"训练|测试|留出|train(?:ing)?|test|holdout"
_BEFORE_RATIO = re.compile(
    rf"(?P<field>{_SPLIT_FIELD})(?:集|数据|样本)?\s*(?:比例|占比|fraction|占)?"
    r"\s*(?:为|是|取|用|占|=|:|：)?(?:总数的|全部数据的)?\s*$", re.I
)
_AFTER_RATIO = re.compile(
    rf"\s*(?:的?(?:数据|样本))?\s*(?:作为|作|用于|用作|用来|留作|划入|进行|用来做|做)?\s*(?P<field>{_SPLIT_FIELD})", re.I
)
_METRICS = {
    "平均绝对百分比误差": "MAPE",
    "平均绝对百分误差": "MAPE",
    "平均绝对误差": "MAE",
    "均方根误差": "RMSE",
    "均方误差": "MSE",
}
_METRIC = re.compile(
    "|".join(_METRICS) + r"|\b(?:RMSE|MAE|MAPE|MSE|AUC|R²)\b", re.I | re.ASCII
)
_ROLE = re.compile(r"主指标|主要指标|报告指标|primary(?: metric)?|按.+排名|优先", re.I)
_NEG = re.compile(r"不要|不用|不采用|不使用|排除|禁用")


def _number(raw):
    if raw[0].isascii():
        return float(raw)
    raw = raw.replace("两", "二")
    if raw == "一百":
        return 100
    if "十" in raw and raw.count("十") == 1:
        a, b = raw.split("十")
        return (_DIGITS.index(a) if a else 1) * 10 + (_DIGITS.index(b) if b else 0)
    if len(raw) == 1:
        return _DIGITS.index(raw)
    raise ValueError(raw)


def _split_fractions(clause):
    """Bind each fraction to the adjacent split specification, not to a reported score."""
    for match in _RATIO.finditer(clause):
        before = clause[:match.start()].rstrip()
        after = clause[match.end():]
        field = _AFTER_RATIO.match(after) or _BEFORE_RATIO.search(before)
        position = re.search(r"(最后|末尾|末|前|后)$", before)
        if not field:
            if not position:
                continue
            prefix = before[:position.start()]
            if prefix and not re.search(r"时间|观测|数据|样本|划分|训练|预测|验证|评估|留出", prefix):
                continue
        percent, tenths, digits, decimal = match.groups()
        if decimal and not field:
            continue
        try:
            value = float(decimal) if decimal else _number(percent or tenths or digits) / (10 if tenths else 100)
        except ValueError:
            yield None, "无法确定划分比例"
            continue
        tail = position and position[1] != "前"
        held_out = field["field"].lower() in {"测试", "留出", "test", "holdout"} if field else bool(tail)
        if position and field and held_out != bool(tail):
            yield value, "执行器使用前段训练、后段评估，指定的样本顺序与其不符"
        else:
            yield round(1 - value, 10) if held_out else value, None


def compile_conditions(state, instruction=""):
    """Compile the active ledger only. The current request also constrains direct API runs."""
    items = [
        i
        for i in state.get("items", [])
        if i["kind"] in ("constraint", "decision", "goal")
    ]
    if instruction and not any(i["body"] == instruction for i in items):
        items.append(dict(body=instruction, source=state.get("source_message")))
    defaults = {"train_fraction": 0.8, "primary_metric": "MAE", "device": "CPU"}
    evidence = {k: [] for k in defaults}

    for item in items:
        for clause in re.split(r"[，,；;。\n]", item["body"]):

            def record(field, value, status="resolved", reason=None):
                evidence[field].append(
                    dict(
                        value=value,
                        parse_status=status,
                        source_quote=clause.strip(),
                        source_turn_id=item.get("source"),
                        revision=item.get("born"),
                        reason=reason,
                    )
                )

            # A reference to registered fields delegates to the frozen ledger. Remove only
            # the bounded reference phrase for ambiguity checks. Explicit values still parse.
            field_name = r"(?:训练比例|训练占比|主指标|主要指标)"
            mention = re.sub(
                rf"(?:沿用|按(?:照)?|使用|采用)(?:本|当前|已有|该)?项目(?:约定|已登记|登记|已设定|既定)?的?{field_name}"
                rf"(?:\s*(?:和|与|及|、)\s*{field_name})*(?=$|\s|报告|评估|核验|计算|执行|运行|进行)",
                "", clause,
            )
            split_ratios = list(_split_fractions(clause))
            for fraction, problem in split_ratios:
                if problem:
                    record("train_fraction", fraction, "unsupported", problem)
                elif _NEG.search(clause) or not 0.1 <= fraction <= 0.95:
                    record("train_fraction", fraction, "unsupported", "训练比例须在 10% 至 95% 之间且明确选用")
                else:
                    record("train_fraction", fraction)
            if not split_ratios and re.search(
                r"训练(?:比例|占比|集比例|集占)|划分比例|train(?:ing)? fraction", mention, re.I
            ):
                record("train_fraction", None, "ambiguous", "请明确训练比例")
            if re.search(
                r"随机(?:打乱|划分|切分|抽取|.+训练)|随机\s*"
                + _NUM
                + r"\s*成|打乱.{0,8}(?:顺序|划分)",
                clause,
            ):
                record(
                    "train_fraction",
                    None,
                    "unsupported",
                    "预测未来的执行器需要按时间顺序划分，无法执行随机划分",
                )
            for role, action in (
                ("训练损失|训练目标函数|training loss", "重训"),
                ("模型选择指标|选择标准|selection metric", "在验证集重选模型"),
                ("早停指标|early stopping", "重选检查点或重训"),
            ):
                if re.search(role, clause, re.I):
                    record(
                        "primary_metric",
                        None,
                        "unsupported",
                        f"当前执行器不支持变更 {clause.strip()}，需要{action}",
                    )
            names = [
                m.group()
                for m in _METRIC.finditer(
                    re.split(r"改为|改用|换成|替换为|改成", clause)[-1]
                )
            ]
            if _ROLE.search(mention) or (
                names
                and re.search(r"不用|不要|排除|改用|改为|评估|评分|评价指标", clause)
            ):
                if not names and not re.search(
                    r"(?:当前|现有|既定|已定|原定|此前的|更新后(?:的)?|生效的|原来的)主指标",
                    clause,
                ):
                    record(
                        "primary_metric", None, "unsupported", "无法识别指定的主指标"
                    )
                for name in names:
                    value = _METRICS.get(name, name.upper())
                    if _NEG.search(clause):
                        record(
                            "primary_metric",
                            value,
                            "excluded",
                            "排除某一指标后仍需明确选用的主指标",
                        )
                    elif value in ("MAE", "RMSE"):
                        record("primary_metric", value)
                    else:
                        record(
                            "primary_metric",
                            value,
                            "unsupported",
                            f"当前评分器支持 MAE 和 RMSE，未实现 {value}",
                        )
            if re.search(
                r"(?:使用|改用|仅用|用)\s*CPU", clause, re.I
            ) and not _NEG.search(clause):
                record("device", "CPU")
            if re.search(
                r"(?:必须|只能|仅用|强制|改用|使用).{0,4}(?:GPU|TPU|显卡)", clause, re.I
            ) and not _NEG.search(clause):
                record("device", None, "unsupported", "此数值执行器仅支持 CPU")

    fields = {}
    for key, sources in evidence.items():
        values = {s["value"] for s in sources if s["parse_status"] == "resolved"}
        excluded = {s["value"] for s in sources if s["parse_status"] == "excluded"}
        problem = next(
            (s for s in sources if s["parse_status"] not in {"resolved", "excluded"}),
            {},
        )
        if not problem and excluded and (not values or values & excluded):
            problem = dict(
                parse_status="conflict" if values else "ambiguous",
                reason="已排除的指标不能用作默认值，请明确主指标",
            )
        status = problem.get("parse_status") or (
            "conflict" if len(values) > 1 else "resolved" if values else "unspecified"
        )
        fields[key] = dict(
            parse_status=status,
            value=next(iter(values))
            if status == "resolved"
            else defaults[key]
            if status == "unspecified"
            else None,
            sources=sources,
            reason=problem.get("reason")
            or (
                "有效条件有冲突"
                if status == "conflict"
                else "当前条件未指定，采用执行器默认值"
                if status == "unspecified"
                else None
            ),
        )
    shared = [dict(item, kind="constraint") for item in state.get("items", []) if item["kind"] == "project_rule"]
    if shared:
        project_fields = compile_conditions({"items": shared})["fields"]
        for key, field in fields.items():
            inherited = project_fields[key]
            if field["parse_status"] == "unspecified" and inherited["parse_status"] != "unspecified":
                fields[key] = {**inherited, "scope": "project"}
    return dict(
        revision=state.get("state_version", state.get("version")),
        effective_scope="forecast",
        split_order="strictly_increasing_time_column",
        fields=fields,
    )


def retained_clauses(original, replacement):
    """Keep separately expressed protocol fields when a single stored item is patched."""

    def fields(text):
        compiled = compile_conditions({"items": [dict(body=text, kind="constraint")]})
        return {k for k, v in compiled["fields"].items() if v["sources"]}

    changed = fields(replacement)
    if not changed:
        return []
    clauses = re.split(r"[，,；;。]|并且|同时", original)
    return [s.strip() for s in clauses if fields(s) and not fields(s) & changed]


class UnresolvedCondition(ValueError):
    """A frozen field prevents only actions requiring this protocol."""


def resolved_settings(compiled):
    fields = compiled["fields"]
    for entry in fields.values():
        if entry["parse_status"] not in ("resolved", "unspecified"):
            raise UnresolvedCondition(entry["reason"])
    return fields["train_fraction"]["value"], fields["primary_metric"]["value"]


def settings(state):
    return resolved_settings(compile_conditions(state))
