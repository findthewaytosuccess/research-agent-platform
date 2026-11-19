"""Compile supported numerical constraints from the exact frozen user clauses."""

import re


def settings(state):
    fraction = 0.8
    metric = "MAE"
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
            fraction = int(pct[1]) / 100
        elif test:
            fraction = 1 - int(test[1]) / 100
        if re.search("主指标|主要指标|primary|按.+排名|优先", s, re.I):
            names = re.findall(r"RMSE|MAE", s, re.I)
            if len(set(n.upper() for n in names)) == 1:
                metric = names[0].upper()
    if not 0 < fraction < 1:
        raise ValueError("无法采用该训练比例")
    return fraction, metric
