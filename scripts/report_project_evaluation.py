"""Retain per-project failures and produce anonymized material for scientific review."""

import argparse, csv, json, random
from pathlib import Path


def read(p):
    return json.loads(p.read_bytes())


def summarize(root):
    frozen = read(root / "freeze.json")
    rows = []
    blind = []
    key = {}
    jobs = frozen["jobs"].copy()
    random.Random(205).shuffle(jobs)
    for index, j in enumerate(jobs):
        w = Path(j["workspace"])
        p = w / "evaluation.json"
        if not p.exists():
            raise ValueError("Evaluation not finished: " + str(p))
        r = read(p)
        u = r.get("usage", {})
        calls = u.get("calls", [])
        rows.append(
            dict(
                project=j["id"],
                family=j["family"],
                arm=j["arm"],
                repeat=j["repeat"],
                method=r["method"],
                execution=r["execution"],
                goal=r["goal"],
                support=r["support"],
                passed=r["ok"],
                calls=len(calls),
                measured_tokens=sum(
                    c.get("usage", {}).get("total_tokens") or 0 for c in calls
                ),
                missing_usage=sum(
                    not c.get("usage", {}).get("total_tokens") for c in calls
                ),
                charged_tokens=u.get("charged_tokens"),
                wall_seconds=r["seconds"],
                status=r.get("status", "failed"),
                bundle=r.get("bundle"),
                reason=r.get("error") or str(r.get("errors", [])),
            )
        )
        name = f"review-{index + 1:03}"
        key[name] = [j["id"], j["arm"], j["repeat"]]
        blind.append(
            dict(
                id=name,
                goal=j["goal"],
                response=r.get("answer", ""),
                measurements=r.get("metrics"),
                expert_method=None,
                expert_execution=None,
                expert_goal=None,
                expert_support=None,
                notes="",
            )
        )
    rows.sort(key=lambda r: (r["project"], r["repeat"], r["arm"]))
    with (root / "paired.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = {}
    for arm in sorted({r["arm"] for r in rows}):
        group = [r for r in rows if r["arm"] == arm]
        first = [r for r in group if r["repeat"] == 1]
        summary[arm] = dict(
            first=len(first),
            **{
                s: sum(r[s] for r in first)
                for s in ("method", "execution", "goal", "support", "passed")
            },
            runs=len(group),
            repeated_projects={
                j: [r["passed"] for r in group if r["project"] == j]
                for j in frozen["repeats"]
            },
            calls=sum(r["calls"] for r in group),
            measured_tokens=sum(r["measured_tokens"] for r in group),
            missing_usage=sum(r["missing_usage"] for r in group),
            wall_sum=round(sum(r["wall_seconds"] for r in group), 1),
        )
    for n, v in [("summary", summary), ("blind-packet", blind), ("sealed-key", key)]:
        (root / (n + ".json")).write_text(
            json.dumps(v, ensure_ascii=False, indent=2), encoding="utf8"
        )
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    print(json.dumps(summarize(p.parse_args().out), indent=2))
