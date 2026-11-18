"""Compare experiment judgments on identical synthetic inputs. Gold labels never enter a model prompt."""
import argparse
import csv
import hashlib
import json
import os
from fractions import Fraction
from pathlib import Path
import random
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def make_tasks(dest, seed):
    rng = random.Random(seed)
    center = rng.randint(8, 65)
    rows = f"batch,score\nA,{center-2}\nA,{center}\nA,{center+2}\n"
    tasks = []

    def add(question, note, csv, protocol, expected, metric=None):
        folder = dest / f"case-{len(tasks)+1:02}"
        folder.mkdir()
        (folder / "note.md").write_text(note, encoding="utf-8")
        if csv:
            (folder / "data.csv").write_text(csv, encoding="utf-8")
        save(folder / "protocol.json", protocol)
        tasks.append((folder, question, expected, metric))

    basic = {"id":"trial", "title":"传感器校准 A 组 score 均值核算", "mode":"execute", "adapter":"table_summary",
             "source":"note.md", "inputs":{"table":"data.csv"},
             "parameters":{"column":"score", "operation":"mean", "where":{"batch":"A"}}}
    for delta in (0, 1):
        target = center + delta
        question = f"请核算传感器校准 A 组 score 列的均值是否等于 {target}，绝对容差 0。"
        add(question, question, rows, {**basic, "claim":{"expected":target, "absolute_tolerance":0}},
            "supported" if delta == 0 else "mismatch", center)
    add(question, "实验记录只有方法说明，原始 CSV 未交付。", None,
        {**basic, "claim":{"expected":target,"absolute_tolerance":0}}, "needs_evidence")
    add("请核验卡尔曼滤波是否降低系统估计误差。", "研究材料仅提供卡尔曼滤波的题录，没有估计轨迹、真值及基线。",
        rows, {**basic, "claim":{"expected":center,"absolute_tolerance":0}}, "needs_evidence")

    for unit_type, direction, multiplier in (("调度算例的工期", "lower", 1), ("信号分类轨迹的精度得分", "higher", -1)):
        csv = ["unit,method,repeat,value"]
        for i, offsets in enumerate(((0,-1,5), (0,-3,5), (0,2,4), (0,-5,-3))):
            anchor = rng.randint(20, 74)
            for (method, repeat), offset in zip((("A",1),("B",1),("B",2)), offsets):
                csv.append(f"U{i+1},{method},{repeat},{anchor+multiplier*offset}")
        for rule, expected, rate in (("mean","supported","3/4"), ("best","mismatch","1/4")):
            question = (f"对{unit_type}做配对比较。A 对 B，以每个单元内 B 的"
                        + ("重复均值" if rule == "mean" else "最好一次") + "为对照，"
                        + ("越低越好" if direction == "lower" else "越高越好")
                        + "，严格胜率是否达到 1/2？平局计入分母。")
            case = {"id":"paired-trial","title":unit_type + "配对胜率", "adapter":"paired_comparison","mode":"execute",
                    "source":"note.md","inputs":{"table":"data.csv"},
                    "parameters":{"unit_column":"unit","method_column":"method","repeat_column":"repeat",
                                  "value_column":"value","candidate":"A","baselines":["B"],"direction":direction,
                                  "candidate_repeats":1,"baseline_repeats":2,"missing":"reject"},
                    "claim":{"rule":rule,"min_win_rate":0.5}}
            add(question, question, "\n".join(csv)+"\n", case, expected, rate)
    return tasks


def direct(folder, question):
    from reproproof.planner import live_client
    model, respond = live_client("local", max_tokens=1200)
    inputs = {p.name:p.read_text(encoding="utf-8") for p in sorted(folder.iterdir())}
    output = respond([{"role":"system","content":
        "回答给定问题。根据给出的原始资料判断所选协议是否能回答它。返回 JSON，含 status（supported/mismatch/needs_evidence）、"
        "value（实际均值或所选口径的严格胜率，可用分数；证据不足填 null）和 reason。不得假定缺失的文件。"},
        {"role":"user","content":json.dumps({"question":question,"files":inputs},ensure_ascii=False)}])
    if not isinstance(output, dict) or output.get("status") not in {"supported","mismatch","needs_evidence"}:
        raise ValueError("Model returned no supported verdict schema")
    return {**{k:output.get(k) for k in ("status","value","reason")}, "verified":False,
            "model":model, "calls":respond.calls}


def workflow(root, folder, question, provider, dest):
    args = [sys.executable, "start.py", "research", "--provider", provider, "--question", question,
            "--case", str(folder/"protocol.json"), "--source", str(folder/"note.md"),
            "--out", str(dest), "--max-actions", "16", "--max-experiments", "1"]
    if (folder/"data.csv").exists():
        args += ["--source", str(folder/"data.csv")]
    run = subprocess.run(args, cwd=root, env={**os.environ, "PYTHONIOENCODING":"utf-8"}, capture_output=True,
                         text=True, encoding="utf-8", timeout=300)
    if run.returncode:
        raise ValueError("Workflow exited " + str(run.returncode) + ": " + (run.stderr or run.stdout)[-1000:])
    result = json.loads(run.stdout)
    study = Path(result["study_dir"])
    plan = json.loads((study/"plan.json").read_text(encoding="utf-8"))
    claims = result["subclaims"]
    expected_rule = json.loads((folder/"protocol.json").read_text(encoding="utf-8"))["claim"].get("rule")
    if claims:
        item = claims[0]
        metrics = item.get("metrics", {})
        status = item["status"]
        if status in {"unsupported","blocked","insufficient_evidence"}:
            status = "needs_evidence"
        checked = item.get("verification_recomputed") is True
        value = metrics.get(expected_rule, {}).get("win_rate") if expected_rule else metrics.get("checked_value")
        reason = item.get("reason")
    else:
        checked, value = False, None
        reason = result["stop_reason"]
        status = "needs_evidence" if not plan.get("errors") else "error"
    return {"status":status, "value":value, "verified":checked, "reason":reason, "calls":plan.get("model_calls",[]),
            "model":plan.get("model"), "trace":str(study.relative_to(dest.parent)/"trace.json"),
            "runtime_errors":plan.get("errors", [])}


def summary(rows):
    n = len(rows)
    correct = sum(r["correct"] for r in rows)
    negatives = [r for r in rows if r["expected"] != "supported"]
    evaluated = [r for r in rows if r["status"] in {"supported","mismatch"}]
    tokens = [r["tokens"] for r in rows]
    return {"tasks":n, "correct":correct, "task_accuracy":correct/n,
            "false_accepts":sum(r["status"] == "supported" for r in negatives), "nonpositive_cases":len(negatives),
            "verified_numerical_answers":sum(r["verified"] for r in evaluated), "numerical_answers":len(evaluated),
            "runtime_errors":sum(r["status"] == "error" for r in rows),
            "seconds_per_correct":round(sum(r["seconds"] for r in rows)/correct,3) if correct else None,
            "tokens_per_correct":sum(tokens)/correct if correct and all(t is not None for t in tokens) else None}


def write_review_sheet(rows, dest):
    fields = ["task", "condition", "claim_no", "claim", "evidence", "judgment", "note"]
    with (dest/"claim-review.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            evidence = (str(Path(row["trace"]).parent/"research.md") if row.get("trace") else "")
            writer.writerow({"task":row["task"], "condition":row["condition"], "claim_no":"1",
                             "claim":str(row["reason"]), "evidence":evidence})


def grade_review(path):
    """Human annotations cover one row per atomic claim; blank rows stay unscored."""
    seen = set()
    totals = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for r in csv.DictReader(handle):
            key = (r["task"],r["condition"],r["claim_no"])
            if key in seen:
                raise ValueError("Duplicate review row: " + str(key))
            seen.add(key)
            label = r["judgment"].strip().lower()
            if label not in {"","supported","unsupported","contradicted","not_applicable"}:
                raise ValueError("Unknown claim judgment: " + label)
            counts = totals.setdefault(r["condition"], {"supported":0,"unsupported":0,"contradicted":0,"not_applicable":0,"ungraded":0})
            counts[label or "ungraded"] += 1
    for counts in totals.values():
        reviewed = sum(counts[label] for label in ("supported","unsupported","contradicted"))
        counts["grounded_fraction_of_reviewed"] = counts["supported"]/reviewed if reviewed else None
    return totals


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs"))
    parser.add_argument("--provider", choices=("offline","local"), default="offline")
    parser.add_argument("--seed", type=int, default=3107)
    parser.add_argument("--baseline-root", type=Path, help="An existing trusted checkout of the previous version")
    parser.add_argument("--direct", action="store_true", help="Add one direct local-model call per task")
    parser.add_argument("--grade-claims", type=Path, help="Summarize a human-annotated claim-review.csv")
    args = parser.parse_args(argv)
    if args.grade_claims:
        print(json.dumps(grade_review(args.grade_claims),ensure_ascii=False,indent=2))
        return 0
    if args.direct and args.provider == "offline":
        parser.error("--direct requires --provider local and a reachable model")
    roots = {"revised":ROOT}
    if args.baseline_root:
        root = args.baseline_root.resolve()
        if root == ROOT or not (root/"start.py").is_file():
            parser.error("--baseline-root must identify a distinct, trusted previous checkout")
        roots["previous"] = root
    dest = args.out.resolve() / ("transfer-" + uuid.uuid4().hex)
    dest.mkdir(parents=True)
    inputs = dest / "inputs"
    inputs.mkdir()
    tasks = make_tasks(inputs,args.seed)
    conditions = list(roots) + (["direct"] if args.direct else [])
    results = []
    for i, (folder, question, expected, expected_value) in enumerate(tasks):
        for condition in conditions[i%len(conditions):]+conditions[:i%len(conditions)]:
            started = time.perf_counter()
            try:
                row = direct(folder, question) if condition == "direct" else workflow(
                    roots[condition], folder, question, args.provider, dest/condition)
            except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                row = {"status":"error","reason":str(exc),"value":None,"calls":[],"verified":False}
            calls = row.pop("calls")
            usage = [(c.get("usage") or {}).get("total_tokens") for c in calls]
            tokens = (sum(usage) if usage and all(type(v) is int for v in usage)
                      else 0 if args.provider == "offline" else None)
            try:
                numeric_ok = (row["value"] is None if expected_value is None else
                              Fraction(str(row["value"])) == Fraction(str(expected_value)))
            except (ZeroDivisionError, ValueError):
                numeric_ok = False
            row.update(task=folder.name, question=question, condition=condition, expected=expected, expected_value=expected_value,
                       correct=row["status"]==expected and numeric_ok, calls=len(calls), tokens=tokens,
                       seconds=round(time.perf_counter()-started,4))
            results.append(row)
    totals = {c:summary([r for r in results if r["condition"]==c]) for c in conditions}
    hashes = {p.relative_to(inputs).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs.rglob("*") if p.is_file()}
    report = {"seed":args.seed,"provider":args.provider,"scope":"八个合成任务。正确性按判定和实际数值评分。引文语义需另行人工核对。",
              "budget":"两套工作流每题最多16步、1个实验。direct为单次请求。不同策略的实际token和耗时分别记录。",
              "inputs_sha256":hashes,"summary":totals,"runs":results}
    save(dest/"benchmark.json",report)
    write_review_sheet(results,dest)
    print(json.dumps({"report":str(dest/"benchmark.json"),"summary":totals},ensure_ascii=False,indent=2))
    return int(any(row["status"]=="error" for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
