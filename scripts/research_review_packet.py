"""Generate independent human worksheets, without assigning reviewer judgments."""

import argparse
import csv
import json
from pathlib import Path
import random
import re


def save(path, rows, fields):
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def build(results, out):
    out.mkdir(parents=True, exist_ok=False)
    load = lambda n: json.loads((results / n).read_text(encoding="utf8"))
    answers = {(r["id"], r["arm"]): r for r in load("outcomes.json")}
    ext = {(r["id"], r["arm"]): r for r in load("extension-outcomes.json")}
    blind = load("reviewer-packet.json")
    keys = load("sealed-key.json")
    rng = random.Random(42)
    samples = []
    pairs = []
    protocols = []
    updates = []
    facts = []
    for item, (blind_id, arm, qid, kind) in zip(blind, keys):
        original = (answers if kind == "original" else ext)[qid, arm]
        path = original.get("report")
        if path:
            text = Path(path).read_text(encoding="utf8")
            # Draw from the actual displayed report, beyond the model's structured claim array.
            candidates = [
                s.strip()
                for s in re.split(r"(?<=[。！？.!?])\s+|\n+", text)
                if len(s.strip()) >= 30
                and not s.lstrip().startswith(("#", "|", "~~~", "'", "{", "[", "http"))
            ]
            candidates = [re.sub(r"\]\([^)]*\)", "]", s)[:1000] for s in candidates] or [original["answer"]]
            for index, s in enumerate(rng.sample(candidates, min(3, len(candidates))), 1):
                samples.append(
                    dict(
                        blind_id=blind_id,
                        sample=index,
                        text=s,
                        is_factual="",
                        has_citation="",
                        source_supports="",
                        reviewer_notes="",
                    )
                )
        if kind == "original":
            facts.append(
                dict(
                    blind_id=blind_id,
                    applicable_gold_facts="",
                    correct_and_supported="",
                    label_source="",
                    reviewer="",
                )
            )
            pairs.append(
                dict(
                    blind_id=blind_id,
                    paper_pair="",
                    evaluated_dimension="",
                    expected_relation="",
                    reported_relation="",
                    independent_label_source="",
                )
            )
        else:
            protocols.append(
                dict(
                    blind_id=blind_id,
                    available=bool(original.get("protocol")),
                    **{f"criterion_{i}": "" for i in range(1, 9)},
                    reviewer="",
                )
            )
            updates.append(
                dict(
                    blind_id=blind_id,
                    applicable_updates="",
                    correct_updates="",
                    unchanged_facts="",
                    preserved_facts="",
                    independent_label_source="",
                )
            )
    for n, rows in (
        ("citation-sample.csv", samples),
        ("gold-coverage.csv", facts),
        ("comparability.csv", pairs),
        ("protocols.csv", protocols),
        ("updates.csv", updates),
    ):
        if rows:
            save(out / n, rows, list(rows[0]))
    (out / "responses.json").write_text(json.dumps(blind, ensure_ascii=False, indent=2), encoding="utf8")
    (out / "README.md").write_text(
        "# 独立盲评工作表\n\n盲评者使用 responses.json 和匿名编号。模式与题号的对应表由主持人单独保存。原题附官方参考答案，部分领域提供综合参考而非逐事实 rubric。请先核实来源与材料版本，再标记逐句语义支持。无合法独立标签的行保持空白。\n\n引用支持精度以带引用的抽样事实为分母；有效引用覆盖率以抽查的全部事实为分母。关键事实按题计算并宏平均。可比性需独立给出四分类真值才可统计混淆矩阵和宏 F1。增量更新需独立复核预定更新点及保持项。八项协议 rubric 各 0/1，第 3、5、7 项为必要条件。没有可评材料时登记缺失，保持原来的六题分母。两名评阅者请分别保存一份工作表，另行核对分歧。\n",
        encoding="utf8",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--results", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    build(a.results, a.out)
