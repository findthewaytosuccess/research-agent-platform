"""Score frozen prediction files. This command never calls a model or a literature provider."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import statistics
import sys

from evaluate_benchmark_repairs import ROOT, load, save, paired

sys.path.insert(0, str(ROOT))
from reproproof.analyst.retrieval import metrics  # noqa: E402
from reproproof.literature_answer import options, score_choices  # noqa: E402


def receipt(folder, name):
    path = folder / (name + ".json")
    if not path.is_file():
        return {"error": "not_run", "receipt": str(path)}
    return {**load(path), "receipt": str(path)}


def memory_scores(folder, groups, original):
    results = {}
    for group, ids in groups.items():
        rows = []
        for key in ids:
            p = receipt(folder, "memory-" + key)
            j = receipt(folder, "judge-" + key)
            strict = (j.get("verdict") or {}).get("label")
            upstream = (j.get("upstream_rubric") or {}).get("label")
            evidence = p.get("evidence") or {}
            rows.append(
                dict(
                    id=key,
                    stance=evidence.get("stance"),
                    prior_stance=evidence.get("prior_stance"),
                    read_rounds=evidence.get("read_rounds", 1),
                    cited=len(evidence.get("sources", [])),
                    strict=strict,
                    upstream=upstream,
                    original_correct=original.get(key),
                    disagreement=(strict == "correct") != (upstream == "yes")
                    if strict and upstream
                    else None,
                    product_error=p.get("error"),
                    judge_error=j.get("error"),
                    product=p["receipt"],
                    judge=j["receipt"],
                )
            )
        result = dict(
            n=len(rows),
            strict=sum(r["strict"] == "correct" for r in rows),
            upstream=sum(r["upstream"] == "yes" for r in rows),
            partial=sum(r["strict"] == "partial" for r in rows),
            two_reads=sum(r["read_rounds"] == 2 for r in rows),
            disagreements=[r["id"] for r in rows if r["disagreement"]],
            ungraded=[r["id"] for r in rows if not r["strict"] or not r["upstream"]],
            rows=rows,
        )
        if group == "original":
            result["paired_to_frozen_original"] = paired(
                [
                    int(r["upstream"] == "yes") - int(bool(r["original_correct"]))
                    for r in rows
                ]
            )
        results[group] = result
    return results


def literature_scores(folder, plan):
    live = folder / "live"
    questions = {r["id"]: r for r in load(folder / "inputs/litqa-confirmation.json")}
    gold = load(folder / "judge/litqa-confirmation.json")
    result = {}
    for arm in ("direct", "harness", "default", "refined-harness", "refined-default"):
        rows = []
        for key in plan["literature"]:
            rec = receipt(live, arm + "-" + key)
            choice = rec if arm == "direct" else rec.get("decision") or {}
            rows.append(
                dict(
                    id=key,
                    options=options("\n".join(questions[key]["choices"])),
                    gold=gold[key]["answer"],
                    decision={k: choice.get(k) for k in ("stance", "choice", "text")}
                    if choice
                    else dict(stance="invalid", text=""),
                    funnel=rec.get("evidence_funnel"),
                    directory_calls=sum(
                        c.get("action") == "discover_tools"
                        for c in (rec.get("harness") or {}).get("controls", [])
                    ),
                    error=rec.get("error"),
                    receipt=rec["receipt"],
                )
            )
        funnels = [r["funnel"] or {} for r in rows]
        result[arm] = {
            "metrics": score_choices(rows),
            "rows": rows,
            "actually_searched": sum(
                bool(f.get("search_calls") or f.get("search_rounds")) for f in funnels
            ),
            "readable_cases": sum(bool(f.get("readable")) for f in funnels),
            "with_verified_support": sum(
                bool(f.get("verified_excerpts") or f.get("supported_claims"))
                for f in funnels
            ),
            "directory_calls": sum(r["directory_calls"] for r in rows),
        }

    return result


def model_ranking(folder, ids):
    labels = load(folder / "judge/scifact.json")
    rows = []
    for key in ids:
        l = receipt(folder / "live", f"ranking-{key}-v1")
        r = receipt(folder / "live", f"ranking-{key}-v2")
        if ("V1" in r and "V1" in l) and (
            l["expansions"] != r["expansions"] or l["V1"] != r["V1"]
        ):
            raise ValueError(
                "Candidate heads or query expansions differ in the paired scorer"
            )
        rows.append(
            dict(
                id=key,
                before=metrics(l.get("V2", []), labels[key])["ndcg10"],
                after=metrics(r.get("V2", []), labels[key])["ndcg10"],
                before_error=l.get("error"),
                after_error=r.get("error"),
            )
        )
    return dict(
        before=statistics.mean(r["before"] for r in rows),
        after=statistics.mean(r["after"] for r in rows),
        **paired([r["after"] - r["before"] for r in rows]),
        rows=rows,
    )


def cost(folder):
    with closing(
        sqlite3.connect(
            (folder / "live/usage.sqlite").resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        db.row_factory = sqlite3.Row
        calls = [
            dict(r)
            for r in db.execute(
                "SELECT owner,model,basis,error,charged,reserved FROM calls"
            )
        ]
    return dict(
        calls=len(calls),
        models=sorted({c["model"] for c in calls}),
        provider_tokens=sum(c["charged"] for c in calls if c["basis"] == "provider"),
        accounted=sum(
            c["reserved"] if c["charged"] is None else c["charged"] for c in calls
        ),
        upper_bound_calls=sum(c["basis"] == "upper_bound" for c in calls),
        inflight=sum(c["charged"] is None for c in calls),
        failed_calls=sum(bool(c["error"]) for c in calls),
    )


def write_summary(path, report):
    def numbers(v):
        if v is None:
            return "未定义"
        return f"{v:.4f}"

    lines = [
        "# ReproProof 本机基准复验",
        "",
        "公开数据、DeepSeek 实际调用。同一题的工作流、最终立场、支持句、版本及错误保存在同目录 JSON 的逐题记录中。",
        "",
        "## 文献问答",
        "",
        "8 道首次评测以外的公开观测题，同一套备选项。两轮工具复演均保留。",
        "",
        "| 入口 | 正确 / 总题 | 有效作答覆盖率 | 有效作答精确率 | 弃答 | 部分 / 非法 / 矛盾 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for arm, values in report["literature"].items():
        m = values["metrics"]
        c = m["counts"]
        lines.append(
            f"| {arm} | {m['correct']} / {m['n']} | {numbers(m['coverage'])} | {numbers(m['precision'])} | {c['abstained']} | {c['partial']} / {c['invalid']} / {c['contradictory']} |"
        )
    lines += [
        "",
        "## 长期记忆",
        "",
        "原始判读使用固定的 LongMemEval rubric 和 DeepSeek 裁判。严格终答判读核对最终立场、遗漏和矛盾。两项均非官方 GPT-4o 榜单成绩。",
        "",
        "| 题组 | 题数 | 上游 rubric 通过 | 严格终答通过 | 启用第二轮原文补读 | 两种裁判分歧 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, r in report["memory"]["final"].items():
        lines.append(
            f"| {name} | {r['n']} | {r['upstream']} | {r['strict']} | {r['two_reads']} | {len(r['disagreements'])} |"
        )
    lines += [
        "",
        "## 检索",
        "",
        "前 50 位的词法排序保留旧策略。标题候选只补至更深的位置。归一化指标不与文献或记忆准确率合并。",
        "",
        "| 同题组 | 前 版 | 当前版 | 平均差值 | 配对 bootstrap 95% 区间 |",
        "| --- | --- | --- | --- | --- |",
    ]

    def compare(name, before, after, m):
        lo, hi = m["bootstrap95"]
        lines.append(
            f"| {name} | {before:.4f} | {after:.4f} | {m['delta']:+.4f} | [{lo:+.4f}, {hi:+.4f}] |"
        )

    for group, r in report["lexical"].items():
        name = "ndcg10" if group.startswith("scifact") else "session_recall7"
        m = r["measures"][name]
        compare(group + " · " + name, m["before"], m["after"], m)
    r = report["scifact_real_reranking"]
    compare(f"{r['n']} 道实际模型重排 · nDCG@10", r["before"], r["after"], r)
    lines += [
        "",
        f"模型重排逐题有 {r['improved']} 道提高、{r['regressed']} 道下降。忽略并列题后，双侧精确符号检验 p={r['two_sided_sign_p']:.3f}。均值的 bootstrap 区间与变化方向的符号检验回答不同问题。",
    ]
    lines += [
        "",
        "## 运行与复核",
        "",
        f"记录 {report['total_calls']} 次模型调用。供应商报告 {report['provider_tokens']:,} tokens，保守计入 {report['accounted_tokens']:,}。本轮计量包含开发失败、重试、对照和裁判。原报告的 886,053 tokens 单独保留。",
        "",
        "记忆裁判适配器曾因字段名不一致报错。失败调用保留在账本，重试从已保存的产品答复开始。同一模型作为裁判仍有偏差，具体分歧见 JSON。",
        "",
        f"待完成或未判读记录数为 {len(report['outstanding'])}。逐题结果、失败指标、下降题和回执路径见 [{path.name}]({path.name})。",
    ]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("original", "probes", "confirmation", "final-memory", "out"):
        p.add_argument("--" + arg, type=Path, required=True)
    args = p.parse_args()
    manifest = load(ROOT / "docs/benchmarks/quality-confirmation-20261127.json")
    split = load(args.final_memory / "split.json")
    original = {
        r["id"]: r["correct"]
        for r in load(args.original / "memory/scored.json")["rows"]
    }
    groups = dict(original=split["memory_old"], holdout=split["memory_holdout"])
    first = memory_scores(args.confirmation / "live", groups, original)
    final = memory_scores(
        args.final_memory / "live",
        {**groups, "fresh": split["memory_confirmation"]},
        original,
    )
    lit = literature_scores(args.confirmation, manifest)
    ranking = model_ranking(args.confirmation, manifest["ranking"])
    charges = {
        k: cost(v)
        for k, v in {
            "development": args.probes,
            "confirmation": args.confirmation,
            "reread": args.final_memory,
        }.items()
    }
    blockers = [
        f"{name}/{g}/{i}"
        for name, arm in (("initial", first), ("final", final))
        for g, res in arm.items()
        for i in res["ungraded"]
    ]
    blockers.extend(
        r["receipt"]
        for res in lit.values()
        for r in res["rows"]
        if r["error"] == "not_run"
    )
    published = load(args.probes / "live/summary-candidates.json")
    report = dict(
        protocol="benchmark repairs / public confirmation v1",
        memory=dict(first=first, final=final),
        literature=lit,
        scifact_real_reranking=ranking,
        lexical=load(args.final_memory / "paired-results.json"),
        development_literature=published["literature"],
        title_experiment=load(args.probes / "title-experiment-paired.json")[
            "scifact_holdout"
        ]["measures"],
        original_summary=str(args.original / "summary-final.json"),
        controls=published["controls"],
        http_chat=receipt(args.confirmation / "http-workbench", "http-receipt"),
        repaired_rank_example=receipt(
            args.confirmation / "live", "refined-ranking-1363-v2"
        ),
        usage=charges,
        total_calls=sum(v["calls"] for v in charges.values()),
        provider_tokens=sum(v["provider_tokens"] for v in charges.values()),
        accounted_tokens=sum(v["accounted"] for v in charges.values()),
        outstanding=blockers,
    )
    report["http_smoke"] = receipt(args.confirmation / "http-workbench", "http-receipt")
    report["rank_recovery"] = [
        load(p)
        for p in sorted((args.confirmation / "live").glob("refined-ranking-*.json"))
    ]
    report["lexical"].update(
        {
            k: v
            for k, v in load(args.final_memory / "paired-results.json").items()
            if k.startswith("memory_")
        }
    )
    save(args.out, report)
    write_summary(args.out, report)
    print(
        "Summary:",
        args.out,
        "outstanding:",
        len(blockers),
        "charged:",
        report["accounted_tokens"],
    )
    return int(bool(blockers) or any(v["inflight"] for v in charges.values()))


if __name__ == "__main__":
    raise SystemExit(main())
