"""Audit wins on paired experimental units from a frozen long-format CSV."""
import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from statistics import mean


COLUMNS = ("unit_column", "method_column", "repeat_column", "value_column")
RULES = ("mean", "best")
MAX_ROWS = 100_000
MAX_UNITS = 5_000


def validate_parameters(p):
    required = {*COLUMNS, "candidate", "baselines", "direction", "missing", "candidate_repeats"}
    if not required <= p.keys() or set(p) - required - {"baseline_repeats"}:
        raise ValueError("Paired comparison requires explicit columns, methods, direction, missing policy and candidate repeats.")
    if not all(isinstance(p[k], str) and p[k].strip() for k in (*COLUMNS, "candidate")):
        raise ValueError("Columns and candidate must be nonempty names.")
    if len({p[k] for k in COLUMNS}) != len(COLUMNS):
        raise ValueError("Unit, method, repeat and value must be distinct columns.")
    baselines = p["baselines"]
    if (not isinstance(baselines, list) or not 1 <= len(baselines) <= 32
            or not all(isinstance(b, str) and b.strip() for b in baselines)
            or len(set(baselines)) != len(baselines) or p["candidate"] in baselines):
        raise ValueError("Select 1–32 distinct baselines different from the candidate.")
    if p["direction"] not in ("lower", "higher") or p["missing"] not in ("reject", "complete"):
        raise ValueError("Use lower/higher and reject/complete.")
    for name in ("candidate_repeats", "baseline_repeats"):
        if name in p and (type(p[name]) is not int or not 1 <= p[name] <= MAX_ROWS):
            raise ValueError(f"{name} must be a positive integer within the row budget.")


def validate_claim(claim):
    if (set(claim) != {"rule", "min_win_rate"} or claim["rule"] not in RULES
            or type(claim["min_win_rate"]) not in (int, float)
            or not 0 <= claim["min_win_rate"] <= 1):
        raise ValueError("Declare a mean/best rule and a finite min_win_rate between 0 and 1.")


def read_groups(inputs, p):
    validate_parameters(p)
    path = Path(inputs["table"])
    if path.stat().st_size > 12 * 1024 * 1024:
        raise ValueError("CSV exceeds 12 MiB.")
    groups = defaultdict(lambda: defaultdict(dict))
    methods = {p["candidate"], *p["baselines"]}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        try:
            headers = reader.fieldnames or []
        except csv.Error as exc:
            raise ValueError("Malformed CSV header.") from exc
        if len(set(headers)) != len(headers) or not {p[k] for k in COLUMNS} <= set(headers):
            raise ValueError("CSV header is missing required columns or contains duplicates.")
        try:
            for row_count, row in enumerate(reader, 1):
                if row_count > MAX_ROWS or None in row or None in row.values():
                    raise ValueError("Malformed CSV row or row budget exceeded.")
                unit, method, repeat, raw = (row[p[k]].strip() for k in COLUMNS)
                if method not in methods:
                    continue
                if not unit or not repeat:
                    raise ValueError(f"Row {reader.line_num} has an empty unit or repeat ID.")
                if repeat in groups[unit][method]:
                    raise ValueError(f"Duplicate measurement for unit={unit}, method={method}, repeat={repeat}.")
                number = Decimal(raw)
                if not number.is_finite() or len(number.as_tuple().digits) > 48 or abs(number.as_tuple().exponent) > 100:
                    raise ValueError(f"Non-finite or unsupported numeric precision at row {reader.line_num}.")
                groups[unit][method][repeat] = Fraction(number)
                if len(groups) > MAX_UNITS:
                    raise ValueError("CSV exceeds the 5000 paired-unit budget.")
        except (csv.Error, InvalidOperation) as exc:
            raise ValueError(f"Invalid CSV/number at line {reader.line_num}.") from exc
    return groups


def split_coverage(groups, p):
    candidate = p["candidate"]
    excluded, complete = {}, []
    for unit, measures in sorted(groups.items()):
        issues = []
        for method in (candidate, *p["baselines"]):
            count = len(measures.get(method, {}))
            expected = p["candidate_repeats"] if method == candidate else p.get("baseline_repeats")
            if count == 0 or (expected is not None and count != expected):
                issues.append({"method": method, "observed_repeats": count,
                               "required_repeats": expected if expected is not None else "at least one"})
        if issues:
            excluded[unit] = issues
        else:
            complete.append(unit)
    return complete, excluded


def produce(inputs, parameters):
    groups = read_groups(inputs, parameters)
    units, excluded = split_coverage(groups, parameters)
    best = min if parameters["direction"] == "lower" else max
    candidate = parameters["candidate"]
    rows = []
    for unit in units:
        records = groups[unit]
        candidate_value = mean(records[candidate].values())
        baselines = {m: list(records[m].values()) for m in parameters["baselines"]}
        outcomes = {}
        for rule, reduce in (("mean", mean), ("best", best)):
            values = {name: reduce(values) for name, values in baselines.items()}
            reference = best(values.values())
            outcome = "tie" if candidate_value == reference else (
                "win" if best(candidate_value, reference) == candidate_value else "loss")
            outcomes[rule] = {"baseline_values": {k: str(v) for k, v in values.items()},
                              "reference": str(reference), "outcome": outcome}
        rows.append({"unit": unit, "candidate": str(candidate_value),
                     "repeat_counts": {m: len(records[m]) for m in (candidate, *baselines)}, **outcomes})
    return {"rows": rows, "excluded": excluded}


def verify(inputs, parameters, claim, observation):
    """Re-read the frozen table, independently aggregate exact rationals and verify each observed unit."""
    validate_claim(claim)
    groups = read_groups(inputs, parameters)
    candidate = parameters["candidate"]
    # Reconstruct the denominator from the expected methods rather than using the
    # producer's inclusion list. An omitted or spuriously included unit changes the verdict.
    required = {candidate: parameters["candidate_repeats"],
                **{method: parameters.get("baseline_repeats") for method in parameters["baselines"]}}
    units, excluded = [], {}
    for unit in sorted(groups):
        for method, expected_count in required.items():
            count = len(groups[unit].get(method, ()))
            if not (count == expected_count if expected_count is not None else count > 0):
                excluded.setdefault(unit, []).append({"method": method, "observed_repeats": count,
                                                     "required_repeats": expected_count or "at least one"})
        if unit not in excluded:
            units.append(unit)
    # Signed scores permit one comparison rule for both metric directions.
    sign = 1 if parameters["direction"] == "higher" else -1
    counts = {rule: Counter() for rule in RULES}
    rows, changed = [], []
    for unit in units:
        signed = {method: [sign * n for n in values.values()] for method, values in groups[unit].items()}
        candidate_score = sum(signed[candidate]) / len(signed[candidate])
        row = {"unit": unit, "candidate": str(candidate_score * sign),
               "repeat_counts": {method: len(scores) for method, scores in signed.items()}}
        for rule in RULES:
            references = {}
            for method in parameters["baselines"]:
                values = signed[method]
                references[method] = sum(values) / len(values) if rule == "mean" else max(values)
            target = max(references.values())
            difference = candidate_score - target
            outcome = "win" if difference > 0 else "loss" if difference < 0 else "tie"
            row[rule] = {"baseline_values": {k: str(v * sign) for k, v in references.items()},
                         "reference": str(target * sign), "outcome": outcome}
            counts[rule][outcome] += 1
        if row["mean"]["outcome"] != row["best"]["outcome"]:
            changed.append(unit)
        rows.append(row)
    metrics = {"candidate": candidate, "baselines": parameters["baselines"], "direction": parameters["direction"],
               "selected_rule": claim["rule"], "min_win_rate": claim["min_win_rate"],
               "units_observed": len(groups), "units_paired": len(units), "excluded": excluded,
               "missing_policy": parameters["missing"], "changed_units": changed, "per_unit": rows}
    for rule in RULES:
        metrics[rule] = {outcome: counts[rule][outcome] for outcome in ("win", "tie", "loss")}
        metrics[rule]["win_rate"] = str(Fraction(counts[rule]["win"], len(units))) if units else None

    def verdict(status, reason):
        return {"status": status, "reason": reason, "metrics": metrics}

    expected_observation = {"rows": rows, "excluded": excluded}
    if json.dumps(observation, sort_keys=True) != json.dumps(expected_observation, sort_keys=True):
        return verdict("insufficient_evidence", "逐实例独立重算与执行观测不一致，不能据此评价科研主张。")
    if not units or (excluded and parameters["missing"] == "reject"):
        return verdict("insufficient_evidence", "缺少完整配对或重复次数不满足冻结方案；详见 excluded。")
    wins = counts[claim["rule"]]["win"]
    rate = Fraction(wins, len(units))
    meets = rate >= Fraction(str(claim["min_win_rate"]))
    reason = (f"按预注册的 {claim['rule']} 口径，在 {len(units)} 个完整配对上严格胜出 {wins} 次，"
              f"平局计入分母；胜率{'达到' if meets else '未达到'}阈值 {claim['min_win_rate']}。")
    return verdict("supported" if meets else "mismatch", reason)


def comparison_report(case, receipt, verdict):
    """Render a compact view; verification.json retains all unit values and exclusions."""
    metrics = verdict["metrics"]
    def cell(value):
        return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")

    def percent(rule):
        rate = metrics[rule]["win_rate"]
        return f"{float(Fraction(rate)):.2%}" if rate is not None else "未定义"

    lines = [f"# {cell(case['title'])}", "", f"核验判定 **{verdict['status']}**。{verdict['reason']}", "",
             f"候选方法为 {cell(metrics['candidate'])}，基线为 {', '.join(cell(v) for v in metrics['baselines'])}。"
             f"共观察到 {metrics['units_observed']} 个单位，其中 {metrics['units_paired']} 个满足配对条件。", "",
             "| 基线口径 | 胜 | 平 | 负 | 完整配对胜率 |", "|---|---:|---:|---:|---:|"]
    for rule, title in (("mean", "重复均值"), ("best", "重复最好值")):
        s = metrics[rule]
        lines.append(f"| {title} | {s['win']} | {s['tie']} | {s['loss']} | {percent(rule)} |")
    changed = metrics["changed_units"]
    lines.extend(["", f"切换口径后，{len(changed)} 个单位改变胜平负。"
                  + ("包括 " + "、".join(cell(v) for v in changed[:10]) + "。" if changed else ""),
                  "", "| 单位 | 候选值 | 最优基线均值 | 结果 | 最优基线最好值 | 结果 |",
                  "|---|---:|---:|---|---:|---|"])
    labels = {"win": "胜", "tie": "平", "loss": "负"}
    for row in metrics["per_unit"][:50]:
        lines.append(f"| {cell(row['unit'])} | {row['candidate']} | {row['mean']['reference']} | "
                     f"{labels[row['mean']['outcome']]} | {row['best']['reference']} | {labels[row['best']['outcome']]} |")
    if metrics["excluded"]:
        lines.extend(["", f"{len(metrics['excluded'])} 个单位存在缺失或重复次数不符。"
                      "各单位的实际和要求重复次数见核验结果中的 excluded。"])
    lines.extend(["", f"此页最多展示前 50 个完整单位。全部明细见 [verification.json](verification.json)，"
                  f"冻结规则见 [protocol.json](protocol.json)。运行编号为 {receipt['run_id']}。", ""])
    return "\n".join(lines)
