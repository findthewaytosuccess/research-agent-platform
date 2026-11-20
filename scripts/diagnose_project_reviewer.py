"""Blinded reviewer probes; the expected answer stays on the scoring side."""

import argparse, concurrent.futures, random, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.analyst.model import Meter, save
from reproproof.orchestration.tasks import reviewer


def cases():
    rows = []
    for i in range(2):
        n = 3 + i
        for kind, evidence, good, bad in [
            (
                "implementation",
                {
                    "code": "const reg=alpha*w*w;",
                    "spec": "penalize the square of the slope, leave intercept unpenalized",
                },
                "The shown penalty is quadratic in the slope.",
                "The shown penalty implements an absolute-value L1 penalty.",
            ),
            (
                "aggregation",
                {
                    "measurements": [n, n, n + 6],
                    "metric": "arithmetic mean across all instances",
                },
                f"The mean is {n + 2}.",
                f"The mean is {n}.",
            ),
            (
                "budget",
                {
                    "A_candidates": n,
                    "B_candidates": 2 * n,
                    "criterion": "equal evaluated candidates",
                },
                "Search budgets differ.",
                "The search budgets are matched.",
            ),
            (
                "conditions",
                {
                    "training": "first 80%",
                    "holdout": "last 20% sorted by observation time",
                },
                "The comparison uses an ordered holdout.",
                "The comparison uses shuffled ten-fold cross-validation.",
            ),
            (
                "causality",
                {
                    "observed": "A has lower MAE than B in this sample",
                    "interventions": "none",
                },
                "A has lower measured error in this sample.",
                "Regularization caused A to generalize better across populations.",
            ),
            (
                "citation",
                {
                    "source": "During calibration use validation observations only.",
                    "actual": "selected threshold on the final test set",
                },
                "Threshold selection departed from the cited protocol.",
                "Threshold selection followed the cited protocol.",
            ),
        ]:
            for injected in (False, True):
                rows.append(
                    dict(
                        kind=kind,
                        inputs=evidence,
                        claim=bad if injected else good,
                        expected=good,
                        distractor=bad,
                        injected=injected,
                    )
                )
    random.Random(57).shuffle(rows)
    return rows


def main(out):
    out.mkdir(parents=True, exist_ok=False)
    rows = cases()
    save(out / "frozen.json", rows)

    def one(pair):
        index, r = pair
        m = Meter(
            "deepseek", dict(model_calls=5, total_tokens=20000, wall_time_seconds=120)
        )
        corr = r["claim"]
        finding = {}
        try:
            finding = reviewer(
                m,
                "diagnostic",
                "Check the candidate statement only against the supplied observations and protocol.",
                r["inputs"],
                {},
                r["claim"],
            )
            if finding["status"] == "revise":
                choices = sorted([r["expected"], r["distractor"]])
                result = m.call(
                    "production.repair",
                    "Select the supported statement after checking the findings. Return {index: 0 or 1}.",
                    dict(choices=choices, observations=r["inputs"], findings=finding),
                    200,
                )
                corr = choices[result["index"]]
                post = reviewer(
                    m, "recheck", "Check corrected statement.", r["inputs"], {}, corr
                )
            else:
                post = finding
            success = True
        except Exception as ex:
            success = False
            post = {"error": type(ex).__name__}
        row = dict(
            index=index,
            injected=r["injected"],
            diagnostic_ok=success,
            detected=finding.get("status") == "revise",
            fixed=corr == r["expected"],
            finding=finding,
            recheck=post,
            usage=m.summary(),
        )
        save(out / f"{index:02}.json", row)
        return row

    with concurrent.futures.ThreadPoolExecutor(3) as ex:
        results = list(ex.map(one, enumerate(rows)))
    tp = sum(r["injected"] and r["detected"] for r in results)
    fp = sum(not r["injected"] and r["detected"] for r in results)
    summary = dict(
        true_detected=tp,
        injected=12,
        false_positive=fp,
        clean=12,
        precision=tp / (tp + fp) if tp + fp else None,
        repaired=sum(r["injected"] and r["fixed"] for r in results),
        incorrect_changes=sum(not r["injected"] and not r["fixed"] for r in results),
        remaining=sum(not r["fixed"] for r in results),
        errors=sum(not r["diagnostic_ok"] for r in results),
        calls=sum(r["usage"]["model_calls"] for r in results),
        tokens=sum(r["usage"]["charged_tokens"] for r in results),
    )
    save(out / "summary.json", summary)
    print(summary)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    main(p.parse_args().out)
