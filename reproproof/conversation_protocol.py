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


def settings(state):
    fractions = set()
    metrics = set()
    for item in state.get("items", []):
        if item["kind"] not in ("constraint", "decision", "goal"):
            continue
        s = item["body"]
        pct = re.search(
            r"(?:前|训练(?:集|比例)?(?:为|占|用)?\s*|train(?:ing)?(?: fraction)?\s*)(\d{1,2})\s*[%％]",
            s,
            re.I,
        )
        test = re.search(r"(?:末|最后|留出(?:集|比例)?(?:为)?\s*)(\d{1,2})\s*[%％]", s)
        if pct:
            fractions.add(int(pct[1]))
        elif test:
            fractions.add(100 - int(test[1]))
        if re.search("主指标|主要指标|primary|按.+排名|优先", s, re.I):
            primary_text = re.split(r"改为|改用|替换为|换成", s)[-1].split("，")[0]
            names = set(n.upper() for n in re.findall(r"RMSE|MAE", primary_text, re.I))
            if len(names) > 1:
                raise ValueError("有多个主指标，请指定其中一个")
            if not names and re.search("MAPE|AUC|MSE|R²|中位数", primary_text, re.I):
                raise ValueError("当前项目评分器仅支持 MAE 和 RMSE")
            metrics.update(names)
        if re.search(r"(?:必须|只能|仅用|强制).{0,4}(?:GPU|显卡)", s, re.I):
            raise ValueError("此数值执行器仅支持 CPU")
    if len(fractions) > 1 or len(metrics) > 1:
        raise ValueError("有效条件有冲突，请修正对应条目后执行")
    fraction = next(iter(fractions), 80) / 100
    metric = next(iter(metrics), "MAE")
    if not 0 < fraction < 1:
        raise ValueError("无法采用该训练比例")
    return fraction, metric
