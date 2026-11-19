"""Freeze the public test subset before answering. Supply a common, already acquired library context map."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import random
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.prepare_research_analyst_data import get
from reproproof.library import LiteratureLibrary

LIT_REV = "5c77cec648430f30611808808861eb86f81d5eaa"
SCHOLAR_REV = "95e6fc52b0a8a0ce0a74956029991e3bb00c38b9"
B0 = "3004fde3736d6392478c326b2f372a91e819978a"
LIT_IDS = (
    "76184ccf",
    "a43e5166",
    "e2fb56b7",
    "eda34fde",
    "925ffe20",
    "8af900bb",
    "6194ebfc",
    "1f1b07d7",
    "fe074387",
    "a45c277e",
    "49d2630e",
    "745f5a0d",
)


def freeze(out, library_root, contexts, profile):
    import pyarrow.parquet as pq
    from scripts.evaluate_research_analyst import BUDGET, LENGTH

    out.mkdir(parents=True, exist_ok=False)
    raw = get(
        f"https://huggingface.co/datasets/futurehouse/lab-bench/resolve/{LIT_REV}/LitQA2/train-00000-of-00001.parquet"
    )
    if hashlib.sha256(raw).hexdigest() != "3e578fdaaa4728a77e884954dbf85ae0e3899791631a3be0838313b3e2334114":
        raise ValueError("LitQA2 bytes changed")
    lit = pq.read_table(io.BytesIO(raw)).to_pylist()
    scholar = json.loads(
        get(
            f"https://raw.githubusercontent.com/AkariAsai/ScholarQABench/{SCHOLAR_REV}/data/scholarqa_multi/human_answers.json"
        )
    )
    rows = []
    judge = {}
    for prefix in LIT_IDS:
        v = next(r for r in lit if r["id"].startswith(prefix))
        opts = [v["ideal"], *v["distractors"]]
        random.Random(v["id"]).shuffle(opts)
        rows.append(
            dict(
                id=v["id"],
                set="LitQA2",
                question=v["question"],
                options=opts,
                sources=v["sources"],
                domain="observational neuroscience/imaging",
            )
        )
        judge[v["id"]] = {"ideal": v["ideal"]}
    for domain in ("physics", "photonics", "cs_hci"):
        for v in sorted((r for r in scholar if r["subject"] == domain), key=lambda r: r["id"])[:4]:
            rows.append(dict(id=v["id"], set="ScholarQABench", question=v["input"], domain=domain))
            judge[v["id"]] = {"expert_answer": v["output"]}
    snapshot = out / "B0.zip"
    subprocess.run(["git", "archive", "--format=zip", "--output", str(snapshot), B0], cwd=ROOT, check=True)
    with zipfile.ZipFile(snapshot) as z:
        z.extractall(out / "baseline")
    lib = LiteratureLibrary(library_root / "library.sqlite")
    if set(contexts) != {r["id"] for r in rows}:
        raise ValueError("Provide a frozen context list (possibly empty) for each question")
    versions = {}
    for refs in contexts.values():
        if len(refs) > 4:
            raise ValueError("Shared explicit-source cap is four")
        for ref in refs:
            if not ref.startswith("library:"):
                raise ValueError("Expected library ID")
            item = lib.get(ref[8:])
            if not item or (profile == "deepseek" and not item.get("public")):
                raise ValueError("Invalid literature access")
            versions[ref] = item.get("content_sha256")
    instruction = "Under a single RTX 3090 and a short evaluation budget, propose two falsifiable hypotheses on this original topic, with a rival explanation and a feasible discriminating experiment. Retain previously sourced observations."
    manifest = dict(
        profile=profile,
        baseline_dir=str((out / "baseline").resolve()),
        library_root=str(library_root.resolve()),
        baseline_embedding="fastembed",
        length=LENGTH,
        budget=BUDGET,
        questions=rows,
        contexts=contexts,
        versions=versions,
        source_versions={"LitQA2": LIT_REV, "ScholarQABench": SCHOLAR_REV},
        extensions={r["id"]: instruction for r in rows[12::2]},
    )
    for n, v in (("eval-manifest.json", manifest), ("eval-judge-only.json", judge)):
        (out / n).write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--library-root", type=Path, required=True)
    p.add_argument("--contexts", type=Path, required=True)
    p.add_argument("--model-profile", choices=("deepseek", "local"), required=True)
    a = p.parse_args()
    freeze(a.out.resolve(), a.library_root.resolve(), json.loads(a.contexts.read_bytes()), a.model_profile)
