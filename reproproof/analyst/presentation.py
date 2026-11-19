"""Derive report views from accepted readings and the recorded pilot, without making model calls."""

from pathlib import Path
import csv
from .model import save


def project(state):
    findings = state["findings"]
    if state.get("pilot"):
        experiment = state["pilot"]
        findings.setdefault("literature_only_answer", findings.get("answer", ""))
        findings["literature_gaps"] = findings.get("literature_gaps", findings.get("gaps", []))
        findings["answer"] = (
            experiment["update"]["statement"]
            + " 评价范围是这批已标注查询。跨数据集推广、资源匹配消融和独立验证仍待完成。"
        )
        findings["gaps"] = [
            dict(text="需要另一个预先固定的查询子集来检验增益能否复现。", sources=[]),
            dict(text="额外计算预算、生成噪声与排序器贡献需要进一步拆分。", sources=[]),
        ]
    studies = []
    for c in state["papers"].values():
        row = {"id": c["id"], "title": c["title"], "access_level": c["access_level"]}
        for k in (
            "problem",
            "mechanism",
            "assumptions",
            "data_split",
            "metric_definition",
            "baselines",
            "resources",
            "results",
            "author_limitations",
            "inferred_limitations",
        ):
            f = c["facts"].get(k)
            row[k] = (
                None
                if f is None
                else {"value": f["value"], "evidence_id": f["evidence_id"], "origin": f["origin"]}
            )
        studies.append(row)
    state["comparison_matrix"] = {
        "question": state["request"]["question"],
        "studies": studies,
        "relations": state["comparison"],
    }
    protocol = state.get("protocol")
    if protocol:
        for k in (
            "primary_explanation",
            "rival",
            "data_version",
            "split",
            "intervention",
            "controls",
            "ablations",
            "randomness",
            "budget",
            "primary_metric",
            "secondary_metrics",
            "support_if",
            "weaken_if",
            "steps",
            "outputs",
            "implementation",
            "missing",
        ):
            protocol.setdefault(k, "未明确，需补充")
        if state.get("pilot"):
            protocol["executed_subtest"] = {
                k: state["pilot"][k] for k in ("run_id", "protocol", "metrics_ref", "denominator")
            }
    return state


def write_tables(state, folder):
    folder = Path(folder)
    matrix = state["comparison_matrix"]
    save(folder / "comparison.json", matrix)
    with (folder / "comparison.csv").open("w", newline="", encoding="utf-8-sig") as f:
        keys = [
            "id",
            "title",
            "access_level",
            "problem",
            "mechanism",
            "assumptions",
            "data_split",
            "metric_definition",
            "baselines",
            "resources",
            "results",
            "author_limitations",
            "inferred_limitations",
        ]
        w = csv.writer(f)
        w.writerow(keys)
        for row in matrix["studies"]:
            w.writerow(
                [
                    (
                        (row[k]["value"] + " [" + row[k]["evidence_id"] + "]")
                        if isinstance(row[k], dict)
                        else row[k] or "未取得"
                    )
                    for k in keys
                ]
            )


def cost_rows(rankings, calls):
    """Join measured expansion/reranker traces in dispatch order; failed calls remain in the ledger."""
    calls = [c for c in calls if c["role"].split("/")[0] in ("expand", "rerank")]
    result = []
    for row in rankings:
        count = row["model_calls"]
        used, calls = calls[:count], calls[count:]
        record = {"query_id": row["id"], "V0_searches": 1, "V1_additional_searches": row["retrievals"] - 1}
        for name, role in (("V1", "expand"), ("V2", "rerank")):
            ops = [v for v in used if v["role"].split("/")[0] == role]
            record.update(
                {
                    name + "_additional_calls": len(ops),
                    name
                    + "_additional_tokens": sum((op.get("usage") or {}).get("total_tokens", 0) for op in ops),
                    name + "_additional_model_seconds": round(sum(op["seconds"] for op in ops), 3),
                }
            )
        result.append(record)
    if calls:
        raise ValueError("Ranking usage does not match query ledger")
    return result
