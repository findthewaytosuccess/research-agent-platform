"""Paired fixed reading benchmark, scored against publisher statements kept outside model requests."""

import argparse
import concurrent.futures
import hashlib
import json
import sys
from pathlib import Path

# An evaluator may execute this file against the archived V1 package.
ROOT = Path(__file__).resolve().parents[1]
PAPERS = ("1706.03762", "1810.04805", "1512.03385", "2010.11929")
NAMES = (
    "the original Transformer",
    "BERT",
    "the ImageNet ResNet paper",
    "the Vision Transformer paper (ViT)",
)
# Each author-reported value has a page/line locator in the frozen PDF text.
FACTS = (
    (
        ("base multi-head attention head count", 8, "P5:L9"),
        ("Adam beta2 used for training", 0.98, "P7:L36"),
        ("learning rate warmup steps", 4000, "P7:L41"),
    ),
    (
        ("WordPiece vocabulary size", 30000, "P4:L12"),
        ("percentage of WordPiece tokens chosen for masking", 15, "P4:L60"),
        ("hidden width H of BERT-Base", 768, "P3:L79"),
    ),
    (
        ("ImageNet SGD mini-batch size", 256, "P4:L145"),
        ("ImageNet weight decay coefficient", 0.0001, "P4:L148"),
        ("ImageNet SGD momentum", 0.9, "P4:L148"),
    ),
    (
        ("number of ViT-Large encoder layers", 24, "P5:L4"),
        ("ViT-Base MLP dimension", 3072, "P5:L3"),
        ("pre-training batch size for supervised ViT", 4096, "P5:L26"),
    ),
)


def freeze(papers, dest, suite=None):
    from reproproof.library import LiteratureLibrary
    from reproproof.analyst.model import save

    dest.mkdir(parents=True, exist_ok=False)
    papers_used = PAPERS if suite is None else [p["arxiv"] for p in suite["sources"]]
    names = NAMES if suite is None else [p["name"] for p in suite["sources"]]
    facts = FACTS if suite is None else [p["facts"] for p in suite["sources"]]
    ids = {}
    for track in ("T1", "T2"):
        root = dest / track
        root.mkdir()
        lib = LiteratureLibrary(root / "library.sqlite")
        ids[track] = []
        for i, ar in enumerate(papers_used):
            file = papers / (ar + ".txt")
            raw = json.loads((papers / (ar + ".json")).read_bytes())
            expected = raw.pop("sha256")
            assert (
                hashlib.sha256((papers / (ar + ".pdf")).read_bytes()).hexdigest()
                == expected
            )
            src = {**raw, "authors": []}
            lines = file.read_text(encoding="utf8").splitlines()
            for _, n, loc in facts[i]:
                line = next(l for l in lines if l.startswith("[" + loc + "]"))
                assert str(n) in line.replace(",", ""), (n, line)
            if track == "T1":
                src.update(
                    access_level="fulltext",
                    text=file.read_text(encoding="utf8"),
                    local_text_path=str(file.resolve()),
                )
            lib.ingest([src])
            key = next(v["id"] for v in lib.list() if v["arxiv_id"] == ar)
            ids[track].append("library:" + key)
            if track == "T2":
                mirror = root / "public-mirror"
                mirror.mkdir(exist_ok=True)
                save(
                    mirror / (ar + ".json"),
                    {
                        "arxiv_id": ar,
                        "title": src["title"],
                        "text": file.read_text(encoding="utf8"),
                        "pdf_sha256": expected,
                        "url": src["url"],
                    },
                )
    singles = [[(i, j)] for i in range(4) for j in range(3)]
    pairs = [
        [(i, t), (j, (t + 1) % 3)]
        for i in range(4)
        for j in range(i + 1, 4)
        for t in (0, 2)
    ]
    prompts = []
    judge = {}
    for track, inputs in (("T1", singles + pairs), ("T2", singles)):
        for seq, items in enumerate(inputs, 1):
            key = f"{track}-{seq:02}"
            clauses = [f"{names[i]}: {facts[i][j][0]}" for i, j in items]
            question = (
                "Find the author-reported value for each of the following in the listed order. Cite the exact passage for each, and distinguish the experimental settings. "
                + " | ".join(clauses)
                + ". Give the numeric answer(s) first."
            )
            relevant = [i for i, j in items]
            refs = relevant + [next(i for i in range(4) if i not in relevant)]
            prompts.append(
                dict(
                    id=key,
                    track=track,
                    question=question,
                    materials=[ids[track][i] for i in refs],
                )
            )
            judge[key] = [
                dict(arxiv=papers_used[i], value=facts[i][j][1], locator=facts[i][j][2])
                for i, j in items
            ]
    if suite:
        save(dest / "budget.json", suite["budget"])
    save(dest / "questions.json", prompts)
    save(dest / "judge-only.json", judge)


def run(question, base, arm, output):
    from reproproof.analyst.service import start_research
    from reproproof.analyst.model import save

    folder = base / question["track"]
    request = dict(
        question=question["question"],
        materials=question["materials"],
        corpus_mode="provided",
        model_profile="deepseek",
        budget=dict(
            model_calls=14,
            total_tokens=48000,
            wall_time_seconds=180,
            papers_to_read=4,
            search_requests=4,
        ),
    )
    if (base / "budget.json").is_file():
        request["budget"] = json.loads((base / "budget.json").read_bytes())
    if arm == "Harness":
        request["mode"] = "harness"
    try:
        s = start_research(request, folder)
        rec = {
            k: s.get(k)
            for k in ("session_id", "usage", "status", "report", "errors", "harness")
        }
        rec["answer"] = s["findings"].get("answer", "")[:3000]
        rec["evidence"] = [
            dict(
                arxiv=c.get("arxiv_id"),
                quote=f.get("quote", ""),
                value=f.get("value", ""),
            )
            for c in s["papers"].values()
            for f in c["facts"].values()
        ]
        rec["coverage"] = {
            c.get("arxiv_id"): c.get("access_level") for c in s["papers"].values()
        }
    except Exception as ex:
        rec = {
            "status": "failed",
            "answer": "",
            "errors": [type(ex).__name__, str(ex)[:160]],
        }
    save(output / (question["id"] + ".json"), rec)
    return question["id"], rec["status"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--papers", type=Path)
    p.add_argument(
        "--suite", type=Path, help="Source and judge manifest used only during freeze"
    )
    p.add_argument("--baseline", type=Path)
    p.add_argument("--mode", choices=["freeze", "V1", "Harness"], required=True)
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    sys.path.insert(0, str((a.baseline or ROOT).resolve()))
    if a.mode == "freeze":
        return freeze(
            a.papers, a.workspace, json.loads(a.suite.read_bytes()) if a.suite else None
        )
    output = a.workspace / a.mode
    output.mkdir(exist_ok=False)
    questions = json.loads((a.workspace / "questions.json").read_bytes())
    with concurrent.futures.ThreadPoolExecutor(a.workers) as pool:
        for key, status in pool.map(
            lambda q: run(q, a.workspace, a.mode, output), questions
        ):
            print(key, status, flush=True)


if __name__ == "__main__":
    main()
