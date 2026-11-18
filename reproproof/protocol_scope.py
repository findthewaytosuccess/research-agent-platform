"""Conservative, inspectable applicability checks for already selected protocols.

These checks do not select a tool or establish semantic entailment. Unsupported
or ambiguous requests retain an explicit gap for a problem-specific protocol.
"""
import re
from fractions import Fraction

SUBJECTS = {
    "conductivity": ("导热", "热导", "thermal conductivity", "conductivity"),
    "filter": ("滤波", "卡尔曼", "kalman", "filtering", "rmse", "估计误差"),
    "decay": ("欧拉", "euler", "ode", "衰减方程", "线性衰减", "终点误差", "终点绝对误差"),
    "schedule": ("排程", "调度", "工期", "工序", "机器互斥", "makespan", "jssp", "ft06", "schedule"),
}
PAIR_TERMS = ("配对", "逐实例", "逐算例", "逐轨迹", "胜率", "paired", "win rate", "win-rate")
OPERATIONS = {
    "mean": ("均值", "平均", "mean", "average"),
    "max": ("最大值", "最高值", "maximum"),
    "min": ("最小值", "最低值", "minimum"),
    "count": ("计数", "多少条", "行数", "count"),
}


def _mentions(text, terms):
    folded = text.casefold()
    return any((re.search(r"(?<![a-z0-9])" + re.escape(term.casefold()) + r"(?![a-z0-9])", folded)
                if term.isascii() else term in folded) for term in terms)


def _subjects(text):
    return {name for name, words in SUBJECTS.items() if _mentions(text, words)}


def _scope_words(protocol):
    p = protocol["parameters"]
    name = protocol["adapter"]
    if name == "ode_decay":
        return SUBJECTS["decay"], ()
    if name == "jssp_schedule":
        return SUBJECTS["schedule"], ()
    if name == "paired_comparison":
        return (p["value_column"], p["candidate"], *p["baselines"]), PAIR_TERMS
    if name == "table_summary":
        return (p["column"],), OPERATIONS.get(p["operation"], ())
    return (), ()



_NUMBER = r"([+-]?(?:\d+/\d+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?))\s*([%％]?)"
CLAIM_PATTERNS = {
    "table_summary": r"(?:均值|平均值|平均数|最小值|最大值|计数|行数|mean|average|count)\s*(?:(?:是否|能否|应当|应|应该|为|等于|是|is|equals?|==|=)\s*)+",
    "ode_decay": r"(?:误差阈值|误差容限|绝对误差|终点误差|error tolerance)\s*(?:(?:是否|应|为|不超过|小于等于|小于|至多|at most|<=|≤|<|=)\s*)+",
    "jssp_schedule": r"(?:工期|makespan)\s*(?:(?:是否|应|为|等于|是|is|equals?|==|=)\s*)+",
    "paired_comparison": r"(?:胜率|win rate)\s*(?:(?:是否|应|能否|达到|至少|不低于|at least|>=|≥)\s*)+",
}


def _claim_value_agrees(question, protocol):
    field = {"table_summary": "expected", "jssp_schedule": "expected",
             "ode_decay": "absolute_tolerance", "paired_comparison": "min_win_rate"}[protocol["adapter"]]
    expected = Fraction(str(protocol["claim"][field]))
    text = question.replace("？", "?")
    for raw, percent in re.findall(CLAIM_PATTERNS[protocol["adapter"]] + _NUMBER, text, re.I):
        try:
            stated = Fraction(raw) / (100 if percent else 1)
        except (ValueError, ZeroDivisionError):
            return False
        if stated != expected:
            return False
    return True

def protocol_alignment(question, protocol):
    name, p = protocol["adapter"], protocol["parameters"]
    words, operations = _scope_words(protocol)
    requested = _subjects(question)
    if not _claim_value_agrees(question, protocol):
        return False, "问题明示的目标数值与冻结协议的主张不同。"
    supported = _subjects(" ".join(words))
    # Paired/general statistics may be explicitly requested for novel metrics.
    # If the question has a named subject, a generic arithmetic operator alone
    # does not bind that subject to a different measurement column.
    if requested and not (requested & supported):
        names_match = (name == "paired_comparison" and not supported
                       and _mentions(question, PAIR_TERMS)
                       and all(_mentions(question, (method,)) for method in (p["candidate"], *p["baselines"])))
        # A generic score/value column can be bound by a declared paired design
        # and the exact method set. A known conflicting metric still requires clarification.
        if not names_match and (supported or not _mentions(question, words)):
            return False, "研究对象与候选协议的输入或指标不匹配。"
    if name == "paired_comparison":
        wants_best = _mentions(question, ("最好一次", "最好值", "最好口径", "最佳口径", "最佳重复", "best of", "best-of", "best run", "best rule"))
        wants_mean = _mentions(question, ("重复均值", "基线均值", "均值口径", "平均口径", "平均值口径", "baseline mean", "mean of", "mean rule"))
        rule = protocol.get("claim", {}).get("rule")
        if (wants_best and not wants_mean and rule != "best") or (wants_mean and not wants_best and rule != "mean"):
            return False, "请求的基线口径与预注册胜率判定不同。"
        directions = {"lower": ("越低越好", "越小越好", "lower is better"),
                      "higher": ("越高越好", "越大越好", "higher is better")}
        if any(p["direction"] != direction and _mentions(question, terms) for direction, terms in directions.items()):
            return False, "用户指定的指标方向与协议不同。"
    if name == "table_summary":
        requested_ops = {op for op, terms in OPERATIONS.items() if _mentions(question, terms)}
        if requested_ops and p["operation"] not in requested_ops:
            return False, "问题请求的统计量与冻结协议不同。"
        if _mentions(question, PAIR_TERMS) and not requested_ops.intersection({p["operation"]}):
            return False, "单列汇总不能回答逐实例配对胜负。"
        if not requested_ops and _mentions(question, ("优于", "是否降低", "是否提升", "better than", "outperforms")):
            return False, "比较效果需要同条件的参照方法或对照组；单个汇总量不能检验效果差异。"
    if name == "ode_decay":
        steps = re.findall(r"(\d+)\s*步|(?<![\w.])(\d+)\s+steps?\b", question, re.I)
        if steps and p["steps"] not in {int(a or b) for a, b in steps}:
            return False, "问题指定的步数与冻结协议不同。"
    explicit = _mentions(question, (protocol["id"], name)) or bool(re.search(
        r"(?:所选|选定|给定|冻结|该|这个|这些|上述|提供的|附件中的)(?:的)?(?:实验)?协议|selected (?:case|protocol)", question, re.I))
    matched = bool(explicit or requested & supported or _mentions(question, (*words, *operations)))
    return matched, ("可执行范围限定为候选协议中的这一项子主张。" if matched
                     else "无法确认候选协议的研究对象或指标对应用户目标，请指明子主张、指标或协议。")


def relevant_source_line(text, protocol):
    words, operations = _scope_words(protocol)
    domains = _subjects(" ".join(words))
    return bool(domains & _subjects(text) or _mentions(text, (*words, *operations)))
