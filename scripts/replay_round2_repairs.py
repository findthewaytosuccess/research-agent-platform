"""Run a pinned user-supplied public benchmark adapter against an explicit checkout and new output tree."""

import argparse
import collections
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

PROJECT = Path(__file__).resolve().parents[1]
PIN = {
    "run_round2.py": "9d35c1e4800ec119aafd39cb45d0fa117447932ac8f3dcf3f70039abed1f4131",
    "score_round2.py": "c7bf4edbbf21bb912fb2d47df6e3592d4a766cd8b9bbc9c40e419472520cf2ac",
    "sources/qasper-evaluator.py": "9f201473b70ebcd605cdb4c7827913a1bcd2d675f022f5d81dc1174d2034f4df",
    "sources/longmemeval-evaluate_qa.py": "ecce9c4c79dc89d99534ac17b383a5cbb5b9f0c69ee98adaf0684742e3d95251",
}
FAMILIES = ("qasper", "pubmedqa", "claim", "memory", "scifact", "litqa")


def read(p):
    return json.loads(p.read_bytes())


def write(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf8")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def stage(source, root, manifest):
    root.mkdir(parents=True, exist_ok=False)
    for k, h in PIN.items():
        if digest(source / k) != h:
            raise ValueError(f"Adapter has changed: {k}")
        dst = root / k
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / k, dst)
    for k in ("sampling-freeze.json", "summary-final.json", "protocol.json"):
        shutil.copyfile(
            source / k, root / (k if k == "sampling-freeze.json" else "baseline-" + k)
        )
    (root / "datasets").mkdir()
    for f in FAMILIES:
        base = "longmem" if f == "memory" else f
        rows = read(source / "datasets" / (base + "-inputs.json"))
        ids = set(manifest.get(f, [x["id"] for x in rows]))
        selected = [x for x in rows if x["id"] in ids]
        if len(selected) != len(ids):
            raise ValueError(f"Unknown case in {f}")
        write(root / "datasets" / (base + "-inputs.json"), selected)
        g = read(source / "datasets" / (base + "-judge.json"))
        write(
            root / "datasets" / (base + "-judge.json"),
            {k: v for k, v in g.items() if k in ids},
        )
        (root / f).mkdir()
    shutil.copyfile(
        source / "datasets/scifact-corpus.json", root / "datasets/scifact-corpus.json"
    )
    write(root / "selection.json", manifest)


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def live(args):
    root = args.out.resolve()
    source = args.source.resolve()
    product = args.product_root.resolve()
    if (
        root.is_relative_to(source)
        or product.is_relative_to(source)
        or args.ledger.resolve().is_relative_to(source)
    ):
        raise ValueError("Use independent output, ledger and explicit live product")
    if args.operation == "prepare":
        return stage(source, root, read(args.manifest) if args.manifest else {})
    sys.dont_write_bytecode = True
    for name, h in PIN.items():
        if digest(root / name) != h:
            raise ValueError(f"Copied adapter changed: {name}")
    run = module("run_round2", root / "run_round2.py")
    sys.path.remove(str(root / "snapshot"))
    sys.path.insert(0, str(product))
    run.SNAP = product
    from reproproof.harness import loop

    if Path(loop.__file__).resolve() != product / "reproproof/harness/loop.py":
        raise RuntimeError("Wrong solver checkout")
    shared = args.ledger.resolve()
    shared.parent.mkdir(parents=True, exist_ok=True)

    class Ledger(run.Budget):
        def __init__(self):
            self.path = shared
            self.LIMIT = args.token_ceiling
            self.CAPS = collections.defaultdict(lambda: self.LIMIT)
            with self.db() as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,owner TEXT,family TEXT,state TEXT,reserve INTEGER,charged INTEGER,measured INTEGER,detail TEXT)"
                )

    class Phase:
        def __init__(self, original):
            self.var = original

        def get(self):
            return root.name + "/" + self.var.get()

        def set(self, x):
            return self.var.set(x)

        def reset(self, x):
            return self.var.reset(x)

    run.Budget = Ledger
    run.GROUP = Phase(run.GROUP)
    if args.operation == "http":
        from round2_http_acceptance import exercise

        run.install_metering()
        exercise(run, root, product)
        return
    if args.operation == "saved-failures":
        from round2_evidence_controls import saved_failures

        saved_failures(run, source, root)
        return
    if args.operation in {"evidence-controls", "rank-controls"}:
        from round2_evidence_controls import evidence_controls, rank_controls

        run.install_metering()
        (evidence_controls if args.operation == "evidence-controls" else rank_controls)(
            run, source, root
        )
        return
    if args.operation == "score":
        if args.family in {"memory", "scifact"}:
            # The pinned scorer also reports a paired comparison with the preceding public round.
            old = source.parent / "benchmark-evaluation-20261127"
            for name in ("memory/scored.json", "scifact/rankings.json"):
                dest = root.parent / "benchmark-evaluation-20261127" / name
                if dest.resolve() != (old / name).resolve():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if not dest.exists():
                        shutil.copyfile(old / name, dest)
                    elif digest(dest) != digest(old / name):
                        raise ValueError("Prior-round scorer input differs")
        score = module("score_round2", root / "score_round2.py")
        if args.family == "qasper":
            score.qasper()
        elif args.family == "scifact":
            from reproproof.analyst.retrieval import score as evaluate

            ranks = read(root / "scifact/rankings.json")
            labels = read(root / "datasets/scifact-judge.json")
            scored = evaluate(ranks, labels)
            cohorts = read(root / "sampling-freeze.json")["cohorts"]["scifact"]
            scored["splits"] = {}
            for split in ("paired", "new"):
                chosen = [v for v in ranks if v["id"] in cohorts.get(split, [])]
                if chosen:
                    scored["splits"][split] = evaluate(
                        chosen, {v["id"]: labels[v["id"]] for v in chosen}
                    )["macro"]
            write(root / "scifact/scored.json", scored)
        elif args.family == "memory":
            live_query = run.query_json

            def cached(owner, family, task, data, maximum=512):
                for file in (root / "requests" / owner).glob("*.request.json"):
                    request = read(file)
                    try:
                        body = json.loads(request["messages"][-1]["content"])
                    except (ValueError, KeyError, TypeError):
                        continue
                    response = file.with_name(
                        file.name.replace(".request.json", ".response.json")
                    )
                    if (
                        body == data
                        and request["messages"][0]["content"] == task
                        and response.is_file()
                    ):
                        v = read(response)
                        if v.get("label") in {"yes", "no"}:
                            return v
                return live_query(owner, family, task, data, maximum)

            run.query_json = cached
            native_load = run.load

            def scoring_input(path):
                path = Path(path)
                if path.name == "message-source-map.json":
                    if not path.is_file():
                        key = path.parent.name.removeprefix("workspace-")
                        record = native_load(root / "memory" / (key + ".json"))
                        if record.get("error"):
                            return {}
                    mapping = native_load(path)
                    aliases_file = root / "memory-import-aliases.json"
                    if aliases_file.is_file():
                        key = path.parent.name.removeprefix("workspace-")
                        aliases = read(aliases_file).get(key, {})
                        return {
                            mid: {
                                **v,
                                "session": aliases.get(v["session"], v["session"]),
                            }
                            for mid, v in mapping.items()
                        }
                return native_load(path)

            run.load = scoring_input
            score.memory()
        else:
            score.categorical(args.family)
        return
    import subprocess

    files = sorted((product / "reproproof").rglob("*.py"))
    signature = hashlib.sha256(
        "".join(
            p.relative_to(product).as_posix() + ":" + digest(p) + "\n" for p in files
        ).encode()
    ).hexdigest()
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=product, text=True
    ).strip()
    if args.product_revision:
        import re

        if not re.fullmatch("[0-9a-f]{7,40}", args.product_revision):
            raise ValueError("Expected a hexadecimal commit ID")
        revision = subprocess.check_output(
            ["git", "rev-parse", "--verify", args.product_revision + "^{commit}"],
            cwd=PROJECT,
            text=True,
        ).strip()
        tree = subprocess.check_output(
            ["git", "ls-tree", "-r", "-z", revision, "--", "reproproof"], cwd=PROJECT
        ).split(b"\0")
        expected = {}
        for entry in filter(None, tree):
            meta, path = entry.split(b"\t", 1)
            if path.endswith(b".py"):
                expected[path.decode()] = meta.split()[2].decode()
        actual = {}
        for file in files:
            data = file.read_bytes()
            actual[file.relative_to(product).as_posix()] = hashlib.sha1(
                b"blob " + str(len(data)).encode() + b"\0" + data
            ).hexdigest()
        if actual != expected:
            raise ValueError("Solver code differs from declared commit")
    stamp = root / ("implementation-" + args.family + ".json")
    protocol = dict(
        commit=revision,
        source_hash=signature,
        solver_root=str(product),
        phase=root.name,
        family=args.family,
        token_ceiling=args.token_ceiling,
        search_override=args.search_requests,
        token_override=args.per_case_tokens,
        input_hash=digest(
            root
            / "datasets"
            / (("longmem" if args.family == "memory" else args.family) + "-inputs.json")
        ),
    )
    if stamp.exists() and read(stamp) != protocol:
        raise ValueError(
            "New implementation, input or budget requires a separate run directory"
        )
    write(stamp, protocol)
    run.install_metering()
    if args.search_requests is not None or args.per_case_tokens is not None:
        if args.family != "litqa":
            raise ValueError("Use budget interventions only with open literature")
        from reproproof.analyst import model

        base = model.Meter

        class ControlledMeter(base):
            def __init__(self, profile, budget, *a, **kw):
                overrides = {}
                if args.search_requests is not None:
                    overrides["search_requests"] = args.search_requests
                if args.per_case_tokens is not None:
                    overrides["total_tokens"] = args.per_case_tokens
                super().__init__(profile, {**budget, **overrides}, *a, **kw)

        model.Meter = ControlledMeter
    if args.family == "memory":
        # The supplied distributions can repeat a complete session in the same haystack.
        # Give every occurrence a collision-free import key and retain the public ID for scoring.
        input_path = root / "datasets/longmem-inputs.json"
        records = read(input_path)
        aliases = {}
        for item in records:
            seen = set()
            used = {s["id"] for s in item["sessions"]}
            for pos, s in enumerate(item["sessions"]):
                original = s["id"]
                if original in seen:
                    renamed = original + "~occurrence-" + str(pos + 1)
                    while renamed in used:
                        renamed += "~"
                    aliases.setdefault(item["id"], {})[renamed] = original
                    s["id"] = renamed
                    used.add(renamed)
                seen.add(original)
        write(root / "memory-import-aliases.json", aliases)
        native_load = run.load
        run.load = (
            lambda path: records if Path(path) == input_path else native_load(path)
        )
        run.memory(args.workers)
    elif args.family == "scifact":
        run.scifact(args.workers)
    else:
        run.research_suite(
            args.family,
            args.workers,
            diagnostic="factorial"
            if args.search_requests is not None or args.per_case_tokens is not None
            else None,
        )
    write(root / ("usage-" + args.family + ".json"), run.BUDGET.summary())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "operation",
        choices=(
            "prepare",
            "run",
            "score",
            "saved-failures",
            "evidence-controls",
            "rank-controls",
            "http",
        ),
    )
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--product-root", type=Path, default=PROJECT)
    p.add_argument(
        "--product-revision",
        help="Verify solver Python blobs against this commit (including archived checkouts)",
    )
    p.add_argument("--manifest", type=Path)
    p.add_argument("--family", choices=FAMILIES, default="qasper")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--token-ceiling", type=int, required=True)
    p.add_argument("--search-requests", type=int)
    p.add_argument("--per-case-tokens", type=int)
    args = p.parse_args()
    os.environ.update(CUDA_VISIBLE_DEVICES="-1", REPROPROOF_NO_LOCAL_MODELS="1")
    os.environ.setdefault(
        "REPROPROOF_PROVIDER_HEALTH_DB",
        str(args.ledger.resolve().parent / "providers.sqlite"),
    )
    live(args)
