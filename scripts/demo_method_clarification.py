"""Controlled missing-Methods case: Pi requests a paper condition before implementing it."""

import argparse, json, sys, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.orchestration.tasks import method_spec
from reproproof.orchestration.pi_rpc import run_pi, compute
from reproproof.analyst.model import Meter, save
from reproproof.research_runtime.store import Registry


def main(out, paper):
    out.mkdir(parents=True, exist_ok=False)
    (out / "source").mkdir()
    reg = Registry(out / "registry", "clarification")
    reg.init()
    m = Meter(
        "deepseek", dict(model_calls=24, total_tokens=90000, wall_time_seconds=240)
    )
    task = {
        "purpose": "Validate the two Adam moment recurrences and bias correction on development gradients.",
        "methods": {
            "raw": "Uncorrected moments",
            "corrected": "Use author-reported exponential decay settings and correct initialization bias.",
        },
        "sources": [
            dict(
                title="Adam, Algorithm 1",
                url="https://arxiv.org/abs/1412.6980",
                quote="Compute bias-corrected second raw moment estimate",
            )
        ],
    }
    goal = "Use the author's documented default beta1 and beta2 for a reduced moment update, with exact evidence for both numerical values."
    sid = str(uuid.uuid4())
    save(
        out / "source/development.json", dict(train=[[0, 1], [1, 2], [2, 3]], x=[1, 2])
    )
    info = {
        "split": "development gradient check only",
        "rows": 3,
        "target": "positive example input",
    }
    partial = method_spec(task, [], goal, reg, out, m, info)
    save(out / "method-v1.json", partial)
    a = reg.register(out / "method-v1.json", "method")["record"]["ref"]
    first = run_pi(
        out,
        goal
        + " Only use the supplied source. When a required decay rate has no numerical citation, return NEED_SOURCE: followed by the precise missing condition to the literature researcher. "
        + json.dumps(partial),
        m,
        sid,
    )
    if "NEED_SOURCE:" not in first.get("message", ""):
        raise ValueError("Production worker did not request source")
    focus = first["message"].split("NEED_SOURCE:", 1)[1]
    save(out / "coding-question.json", dict(question=focus, method_ref=a))
    doc = dict(
        title="Adam: A Method for Stochastic Optimization v9",
        ref="arxiv:1412.6980v9",
        text=paper.read_text(encoding="utf8"),
        url="https://arxiv.org/pdf/1412.6980v9",
    )
    full = method_spec(task, [doc], goal, reg, out, m, info, focus)
    save(out / "method-v2.json", full)
    b = reg.register(out / "method-v2.json", "method", deps=[a])["record"]["ref"]
    second = run_pi(
        out,
        "Here is the revised method specification. Implement helper.js and main.js in CommonJS. main.js must export module.exports={predict}; predict(train,x) takes TWO arguments; ignore train for this development check. Return ONLY {raw: number[], corrected: number[]}, each array of length x.length. x contains each first-step gradient g; return arrays raw=m for the FIRST step and corrected=mhat, for each independent gradient, from zero initialization. Include second moment recurrence in helper. Run test_project. "
        + json.dumps(
            {k: full[k] for k in ("requirements", "choices", "blocking")},
            ensure_ascii=False,
        ),
        m,
        sid,
    )
    modules = {
        p.name: p.read_text(encoding="utf8") for p in (out / "source").glob("*.js")
    }
    res = compute(modules, dict(train=[[0, 0]], x=[2, 3]))
    ok = all(
        abs(v - x) < 1e-7
        for k, want in [("raw", [0.2, 0.3]), ("corrected", [2, 3])]
        for v, x in zip(res[k], want)
    ) and all(len(a) == 2 for a in res.values())
    save(
        out / "receipt.json",
        dict(
            gap=focus,
            versions=[a, b],
            checked=ok,
            observed=res,
            pi_status=second["status"],
            usage=m.summary(),
        ),
    )
    print(ok)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--paper", type=Path, required=True)
    a = p.parse_args()
    main(a.out.resolve(), a.paper)
