"""Run a nested literature study, explicitly select a retained hypothesis, and inspect its actual feedback."""

import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.model import save
from reproproof.analyst import service
from reproproof.research_runtime.store import Registry


def run(args):
    request = dict(
        mode="harness",
        model_profile=args.provider,
        materials=args.material,
        pilot_dataset=str(args.dataset.resolve()),
        corpus_mode="provided",
        budget=dict(
            model_calls=50,
            total_tokens=240000,
            pilot_queries=args.queries,
            papers_to_read=10,
            wall_time_seconds=900,
        ),
        harness={"tools": ["research.study"]},
        question=(
            "针对科学文献检索，深入比较所选文献在查询扩展、固定候选重排及计算预算上的证据，逐篇标注出处。"
            "提出竞争解释。请将首选假设限定为一个可执行的样本内子问题：原始 BM25 为 V0，双查询扩展加 RRF 为 V1，"
            "同候选集的语言模型重排为 V2；检验 V2 相对 V1 在冻结标注查询上的平均 nDCG@10 差值方向。"
            "把需要另做的显著性检验、稠密编码器实验与这个子问题分开。"
            "本轮仅形成文献结论、假设和实验协议，等待我选择。"
        ),
    )
    first = service.start_research(request, args.root)
    result = dict(
        research=first["session_id"],
        revisions=[first["revision"]],
        first_report=first["report"],
        paper_count=len(first["papers"]),
        first_status=first["status"],
        first_usage=first["usage"],
        errors=first["errors"],
        study=first.get("study"),
    )
    save(args.out, result)
    if (
        first["status"] != "completed"
        or not first.get("study")
        or not first["hypotheses"].get("retained")
    ):
        raise ValueError("No usable handoff; see the first report and receipt")
    selected = args.select or first["protocol"]["hypothesis_id"]
    second = service.continue_research(
        args.root, first["session_id"], "继续验证选定假设，执行协议并报告结果及限制。", selected=selected
    )
    result.update(
        revisions=result["revisions"] + [second["revision"]],
        second_status=second["status"],
        selected=selected,
        second_report=second["report"],
        second_usage=second["usage"],
        feedback=second.get("study_feedback", []),
        experiment_actions=second["harness"]["actions"],
    )
    save(args.out, result)
    if second["status"] != "completed" or not second.get("pilot") or not result["feedback"]:
        raise ValueError(
            "Selected protocol has no completed pilot; inspect its readiness and missing evidence"
        )
    reg = Registry(Path(second["report"]).parent.parent / "registry", "analyst-" + second["session_id"])
    feedback = result["feedback"][-1]
    with reg.db() as db:
        protocol = json.loads(reg.read(db, feedback["protocol_ref"]))
        metrics = json.loads(reg.read(db, feedback["metrics_ref"]))
    if protocol["study_key"] != feedback["study_key"] or metrics["macro"] != second["pilot"]["macro"]:
        raise ValueError("Published protocol and metrics do not match the tested hypothesis")
    folder = Path(second["report"]).parent / "pilot"
    rankings = json.loads((folder / "rankings.json").read_bytes())
    labels = json.loads((folder / "labels.json").read_bytes())

    def ndcg(ranking, relevant):
        gain = sum(1 / math.log2(i + 2) for i, doc in enumerate(ranking[:10]) if doc in relevant)
        ideal = sum(1 / math.log2(i + 2) for i in range(min(10, len(relevant))))
        return gain / ideal

    paired = [
        ndcg(row.get("V2", []), labels[row["id"]]) - ndcg(row.get("V1", []), labels[row["id"]])
        for row in rankings
    ]
    delta = sum(paired) / len(paired)
    if len(paired) != second["pilot"]["denominator"] or not math.isclose(
        delta, feedback["update"]["paired_ndcg_delta"], abs_tol=1e-12
    ):
        raise ValueError("Raw rankings and relevance labels disagree with the reported difference")
    result.update(
        verified=True,
        paired_deltas=paired,
        recomputed_delta=delta,
        macro=metrics["macro"],
        denominator=second["pilot"]["denominator"],
    )
    save(args.out, result)
    third = service.continue_research(
        args.root,
        first["session_id"],
        "请用 study.read 读取 feedback 对象，说明上轮假设实测差值与适用范围，引用指标工件。无需重新执行实验。",
    )
    actions = third["harness"]["actions"]
    recall = any(
        r["tool"] == "study.read"
        and r["status"] == "observed"
        and r["arguments"].get("object") == "feedback"
        for r in actions
    )
    result.update(
        revisions=[*result["revisions"], third["revision"]],
        third_status=third["status"],
        third_report=third["report"],
        third_usage=third["usage"],
        recall_verified=recall
        and not third.get("pilot")
        and feedback in third.get("study_feedback", []),
    )
    save(args.out, result)
    if third["status"] != "completed" or not result["recall_verified"]:
        raise ValueError("Follow-up did not read the pinned feedback or repeated the experiment")
    print(result["second_report"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, required=True, help="Workspace containing the registered literature"
    )
    parser.add_argument("--out", type=Path, required=True, help="New JSON receipt path")
    parser.add_argument("--material", action="append", required=True)
    parser.add_argument("--provider", choices=["local", "deepseek"], default="local")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--queries", type=int, default=4)
    parser.add_argument(
        "--select", help="Retained ID; default is the child protocol's selected hypothesis"
    )
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Choose a new receipt path")
    run(args)
