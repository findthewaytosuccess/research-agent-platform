"""Run the two-turn literature-to-CSV research example using the ordinary agent API."""
import argparse
import json
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.agent import run_agent
from reproproof.engine import replay


def demo(out, provider="offline"):
    root = Path(out).resolve() / ("project-demo-" + uuid.uuid4().hex[:12])
    project = "paired-review"
    options = dict(out=root, provider=provider, project_id=project, source_scope="selected",
                   embedding="lexical", network=False)
    design = json.loads((ROOT/"examples/paired/scheduling.json").read_text(encoding="utf-8"))
    spec = {k:design[k] for k in ("parameters","claim")}
    notes = [ROOT/"examples/project_demo"/f for f in ("mean_protocol.md","best_protocol.md")]
    initial = run_agent("比较两份方法笔记，随后核验 DF 对 Base 的工期配对胜率，使用所选注册设计，并生成研究报告。",
                        sources=notes, paired_spec=spec, **options)
    second = run_agent("我补了 CSV，请继续上轮配对比较，列出两种口径并写入报告。",
                       sources=[ROOT/"examples/paired/scheduling.csv"], **options)
    def task_map(record):
        return {t["task"]:t for t in record.get("project_tasks",[])}
    one, two = task_map(initial), task_map(second)
    reviewed = one.get("review", {})
    retained = set(reviewed.get("evidence_ids", [])) & set(two.get("review",{}).get("evidence_ids", []))
    claim = next(iter(second.get("subclaims", [])), {})
    checked = replay(Path(claim["run_dir"])) if claim.get("run_dir") else {}
    metrics = checked.get("metrics",{})
    report = Path(second["report"]).read_text(encoding="utf-8")
    mean_rate = metrics.get("mean",{}).get("win_rate")
    best_rate = metrics.get("best",{}).get("win_rate")
    def sourced_comparison(turn):
        folder = Path(turn["report"]).parent
        hits = json.loads((folder / "retrieval.json").read_text(encoding="utf-8"))
        synthesis = json.loads((folder / "synthesis.json").read_text(encoding="utf-8"))
        documents = {hit["chunk_id"]: hit["document_id"] for hit in hits}
        return any(len({documents[item["chunk_id"]] for item in entry["evidence"]}) >= 2
                   for entry in synthesis.get("comparisons", []))

    assertions = {
        "both_turns_include_a_sourced_comparison": all(sourced_comparison(turn) for turn in (initial, second)),
        "literature_comparison_finished": reviewed.get("status") == "completed" and two.get("review", {}).get("status") == "completed",
        "reviewed_two_distinct_notes":len(set(reviewed.get("document_ids",[]))) == 2,
        "first_turn_waited_for_csv":one.get("experiment",{}).get("status") == "needs_evidence" and not initial.get("subclaims"),
        "continued_using_both_notes":len(retained) >= 2,
        "independent_replay":checked.get("verification_recomputed") is True,
        "both_win_rates":mean_rate == "2/3" and best_rate == "1/3",
        "visible_in_final_report":all(x in report for x in ("2/3","1/3","I1")),
        "project_finished":second["status"] == "completed" and two.get("experiment",{}).get("status") == "completed",
    }
    result = {"passed":all(assertions.values()), "checks":assertions, "provider":provider,
              "graph":second.get("graph"), "first_status":initial["status"], "second_status":second["status"],
              "mean_rule_win_rate":mean_rate, "best_rule_win_rate":best_rate,
              "first_report":str(Path(initial["report"]).relative_to(root)),
              "second_report":str(Path(second["report"]).relative_to(root)),
              "verified_run":claim.get("run_id"), "project":project}
    path = root/"demo-result.json"
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return {**result,"receipt":str(path),"report":second["report"]}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=Path("runs"))
    parser.add_argument("--provider",choices=("offline","local"),default="offline")
    opts=parser.parse_args()
    result=demo(opts.out,opts.provider)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result["passed"] else 1)
