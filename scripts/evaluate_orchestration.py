"""Paired project-level evaluations. Each worker imports exactly one product checkout."""

import argparse, concurrent.futures, csv, hashlib, json, math, shutil, statistics, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKS = ("simple-statistics-regression", "adam-bias-ablation", "environment-neighbors")
DEV = [
    ("D1", 0, "nile", "year", "volume"),
    ("D2", 1, "engel", "income", "foodexp"),
    ("D3", 2, "elnino", "JAN", "JUL"),
]
FINAL = [
    ("F1", 0, "copper", "COPPERPRICE", "WORLDCONSUMPTION"),
    ("F2", 0, "longley", "POP", "TOTEMP"),
    ("F3", 1, "stackloss", "AIRFLOW", "STACKLOSS"),
    ("F4", 1, "strikes", "iprod", "duration"),
    ("F5", 2, "macrodata", "realgdp", "realcons"),
    ("F6", 2, "elnino", "MAR", "OCT"),
]
GOALS = (
    "适配固定版本的最小二乘科研库，比较带截距与强制过原点拟合",
    "实现论文中 Adam 的一阶和二阶矩优化，在相同训练设置下消融偏差校正",
    "迁移局部回归到这份新数据，比较一个和五个近邻的均匀加权预测",
)
BUDGET = dict(
    model_calls=45,
    total_tokens=200000,
    wall_time_seconds=480,
    papers_to_read=5,
    search_requests=0,
)


def read(p):
    return json.loads(p.read_bytes())


def save(p, v):
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2), encoding="utf8")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def freeze(dest, data, dev, confirmation=False):
    sys.path.insert(0, str(ROOT))
    from reproproof.harness.catalog import Catalog
    from reproproof.library import LiteratureLibrary

    dest.mkdir(parents=True, exist_ok=False)
    jobs = []
    projects = DEV if dev else FINAL
    if confirmation:
        projects = [
            ("F1", 0, "grunfeld", "capital", "invest"),
            ("F2", 0, "danish_data", "lry", "lrm"),
            ("F3", 1, "ccard", "INCOME", "AVGEXP"),
            ("F4", 1, "sunspots", "YEAR", "SUNACTIVITY"),
            ("F5", 2, "committee", "STAFF", "BILLS104"),
            ("F6", 2, "nile", "year", "volume"),
        ]
    shared_budget = {
        **BUDGET,
        **({"model_calls": 34, "total_tokens": 160000} if confirmation else {}),
    }
    for id, index, name, x, y in projects:
        p = dest / id
        p.mkdir()
        pack = p / "package"
        shutil.copytree(ROOT / "examples/research-orchestration" / PACKS[index], pack)
        t = read(pack / "task.json")
        t["seed"] = {k: v for k, v in t.get("seed", {}).items() if k != "main.js"}
        goal_stem = GOALS[index]
        if id == "F2":
            t["methods"] = {
                "ols_full": t["methods"]["ols_intercept"],
                "ols_recent": "Use the same pinned least-squares solver with intercept on only the last ceil(n_train/2) rows of the training block; center x at first retained training x; if x constant return subset mean y.",
            }
            goal_stem = "适配最小二乘科研库，在同一批测试数据比较全训练窗口和最近半个训练窗口（向上取整）的带截距拟合"
        if id == "F4":
            method = t["methods"]["adam_corrected"]
            t["methods"] = {
                "adam_fullrate": method,
                "adam_lowrate": method.replace("0.02", "0.002"),
            }
            goal_stem = "实现有双矩偏差校正的 Adam；固定所有其他条件，消融两种学习率 0.02 和 0.002"
        if id == "F6":
            t["methods"] = {
                "knn_5": t["methods"]["knn_5"],
                "knn_inverse": "Select the same five nearest training rows, with ties broken by training row order. If any selected distances are zero, predict the mean response of just those zero-distance neighbors. Otherwise use weights proportional to inverse absolute distance.",
            }
            goal_stem = "在新的季节温度映射中诊断五近邻均匀权重与距离倒数权重的差异"
        (pack / "main.js").unlink(missing_ok=True)
        save(pack / "task.json", t)
        path = p / "source.csv"
        with (
            next((data / name).glob("*.csv")).open(encoding="utf-8-sig") as f,
            path.open("w", encoding="utf8", newline="") as g,
        ):
            writer = csv.writer(g)
            writer.writerow([x, y])
            writer.writerows((r[x], r[y]) for r in csv.DictReader(f))
        goal = f"在 {name} 数据上，以 {x} 预测 {y}。{goal_stem}。遵循所给方法协议，用前80%行训练、其余留出评估，交付可复跑的多模块工程、原始预测、MAE和RMSE及有范围限定的判断。"
        libtext = (
            (pack / "source.txt").read_text(encoding="utf8")
            + "\nResearch protocol (engineering choices):\n"
            + json.dumps(t["methods"], ensure_ascii=False)
        )
        for arm in ["B2"] if dev else ["B0", "B1", "B2"]:
            for repeat in range(1, 4 if not dev and id in ("F1", "F3") else 2):
                work = p / (arm + "-" + str(repeat))
                work.mkdir()
                cat = Catalog(work)
                if arm != "B0":
                    cat.install(pack)
                cat.install(ROOT / "examples/harness/forecast")
                if dev:
                    dataset = cat.dataset(path, True)
                else:
                    with path.open(encoding="utf8") as f:
                        released = list(csv.DictReader(f))
                    cut = int(len(released) * 0.8)
                    labels = [float(r[y]) for r in released[cut:]]
                    for r in released[cut:]:
                        r[y] = ""
                    redacted = work / "public-training-and-features.csv"
                    with redacted.open("w", encoding="utf8", newline="") as f:
                        wr = csv.DictWriter(f, fieldnames=[x, y])
                        wr.writeheader()
                        wr.writerows(released)
                    dataset = cat.dataset(redacted, True)
                    vault = work / "private-scoring"
                    vault.mkdir()
                    save(
                        vault / (sha(redacted) + ".json"), dict(column=y, labels=labels)
                    )
                lib = LiteratureLibrary(work / "library.sqlite")
                fp = work / "public-method.txt"
                fp.write_text(libtext, encoding="utf8")
                paper = t["sources"][0]
                pid = lib.ingest(
                    [
                        dict(
                            title=paper["title"],
                            authors=[],
                            url=paper["url"],
                            provider="user",
                            text=libtext,
                            local_text_path=str(fp.resolve()),
                            access_level="fulltext",
                            public=True,
                        )
                    ]
                )["paper_ids"][0]
                jobs.append(
                    dict(
                        id=id,
                        arm=arm,
                        repeat=repeat,
                        workspace=str(work.resolve()),
                        dataset=dataset,
                        source_sha=sha(path),
                        package_sha={
                            v.name: sha(v) for v in pack.iterdir() if v.is_file()
                        },
                        goal=goal,
                        paper="library:" + pid,
                        x=x,
                        y=y,
                        methods=list(t["methods"]),
                        family=index,
                    )
                )
    save(
        dest / "freeze.json",
        {
            "jobs": jobs,
            "budget": shared_budget,
            "maximum_calls": len(jobs) * shared_budget["model_calls"],
            "maximum_tokens": len(jobs) * shared_budget["total_tokens"],
            "repeats": ["F1", "F3"],
            "criteria": "all required method predictions match an independent implementation; formal heldout execution; deliverable archive/metrics; bounded direction in report; keep every first attempt",
            "code": {
                p.relative_to(ROOT).as_posix(): sha(p)
                for p in sorted((ROOT / "reproproof").rglob("*"))
                if p.is_file() and p.suffix in {".py", ".ts", ".mjs"}
            },
            "reference_sha256": sha(Path(__file__)),
        },
    )


def reference(train, xs, family, case=""):
    if case == "F2":
        return {
            "ols_full": reference(train, xs, 0)["ols_intercept"],
            "ols_recent": reference(train[len(train) // 2 :], xs, 0)["ols_intercept"],
        }
    if case == "F6":
        out = reference(train, xs, 2)
        del out["knn_1"]
        out["knn_inverse"] = []
        for q in xs:
            near = sorted(train, key=lambda r: abs(r[0] - q))[:5]
            equal = [v for u, v in near if u == q]
            out["knn_inverse"].append(
                statistics.mean(equal)
                if equal
                else sum(v / abs(u - q) for u, v in near)
                / sum(1 / abs(u - q) for u, v in near)
            )
        return out
    x = [r[0] for r in train]
    y = [r[1] for r in train]
    a = statistics.mean(x)
    b = statistics.mean(y)
    z = [u - a for u in x]
    t = [v - b for v in y]
    if family == 0:
        slope = (
            sum(u * v for u, v in zip(z, t)) / sum(u * u for u in z) if any(z) else 0
        )
        origin = sum(u * v for u, v in train) / sum(u * u for u in x) if any(x) else 0
        return {
            "ols_intercept": [b + slope * (u - a) for u in xs],
            "ols_origin": [origin * u for u in xs],
        }
    if family == 1:
        sx = statistics.pstdev(x) or 1
        sy = statistics.pstdev(y) or 1
        out = {}
        variants = (
            [("adam_fullrate", True, 0.02), ("adam_lowrate", True, 0.002)]
            if case == "F4"
            else [("adam_corrected", True, 0.02), ("adam_uncorrected", False, 0.02)]
        )
        for name, corrected, rate in variants:
            w = m = v = 0
            for step in range(1, 33):
                g = statistics.mean(
                    (w * u / sx - j / sy) * u / sx for u, j in zip(z, t)
                )
                m = 0.9 * m + 0.1 * g
                v = 0.999 * v + 0.001 * g * g
                w -= (
                    rate
                    * (m / (1 - 0.9**step) if corrected else m)
                    / (math.sqrt(v / (1 - 0.999**step) if corrected else v) + 1e-8)
                )
            out[name] = [b + sy * w * (u - a) / sx for u in xs]
        return out
    return {
        f"knn_{k}": [
            statistics.mean(
                train[i][1]
                for i in sorted(range(len(train)), key=lambda i: abs(train[i][0] - q))[
                    :k
                ]
            )
            for q in xs
        ]
        for k in (1, 5)
    }


def worker(dest, job, baseline):
    j = read(dest / "freeze.json")["jobs"][job]
    w = Path(j["workspace"])
    output = w / "evaluation.json"
    if output.exists():
        raise FileExistsError(output)
    sys.path.insert(0, str(baseline.resolve() if j["arm"] == "B0" else ROOT))
    from reproproof.analyst.service import start_research
    from reproproof.analyst.model import Meter

    budget = read(dest / "freeze.json")["budget"]
    meter = Meter("deepseek", budget)
    c = {"dataset": j["dataset"]}
    if j["arm"] != "B0":
        c["project_review"] = j["arm"] == "B2"
    started = time.monotonic()
    result = dict(
        id=j["id"],
        arm=j["arm"],
        repeat=j["repeat"],
        method=False,
        execution=False,
        goal=False,
        support=False,
        ok=False,
    )
    try:
        state = start_research(
            dict(
                question=j["goal"],
                materials=[j["paper"]],
                mode="harness",
                model_profile="deepseek",
                corpus_mode="provided",
                harness=c,
                budget=budget,
            ),
            w,
            meter=meter,
        )
        result.update(
            status=state["status"],
            report=state["report"],
            session=state["session_id"],
            errors=state["errors"],
            answer=state["findings"]["answer"],
        )
        bundles = sorted(Path(state["report"]).parent.glob("experiment/*/delivery"))
        if bundles:
            b = bundles[-1]
            raw = read(b / "data.json")
            pred = read(b / "predictions.json")
            ref = reference(raw["train"], raw["x"], j["family"], j["id"])
            correct = set(pred) == set(ref) and all(
                len(pred[k]) == len(v)
                and all(
                    math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-7)
                    for a, b in zip(pred[k], v)
                )
                for k, v in ref.items()
            )
            result.update(
                method=correct,
                execution=True,
                bundle=str(b.parent / "project.zip"),
                metrics=read(b / "metrics.json"),
            )
            result["goal"] = correct and state["status"] == "completed"
            metrics = result["metrics"]
            best = min(metrics, key=lambda k: metrics[k]["MAE"])
            answer = result["answer"]
            result["support"] = correct and (
                best.lower() in answer.lower()
                or any(
                    format(metrics[best]["MAE"], fmt) in answer
                    for fmt in (".2f", ".3f", ".4f")
                )
            )
            result["ok"] = all(
                result[k] for k in ("method", "execution", "goal", "support")
            )
    except Exception as e:
        result["error"] = type(e).__name__ + ": " + str(e)[:450]
    result.update(usage=meter.summary(), seconds=time.monotonic() - started)
    save(output, result)
    print(j["id"], j["arm"], j["repeat"], result["ok"], flush=True)


def batch(dest, baseline, workers):
    jobs = read(dest / "freeze.json")["jobs"]

    def one(i):
        w = Path(jobs[i]["workspace"])
        if (w / "evaluation.json").exists():
            return
        with (w / "run.log").open("wb") as f:
            r = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--out",
                    str(dest),
                    "--baseline",
                    str(baseline),
                    "--index",
                    str(i),
                ],
                stdout=f,
                stderr=f,
                timeout=600,
            )
        print(
            jobs[i]["id"], jobs[i]["arm"], jobs[i]["repeat"], r.returncode, flush=True
        )

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        list(pool.map(one, range(len(jobs))))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--data", type=Path)
    p.add_argument("--dev", action="store_true")
    p.add_argument("--confirmation", action="store_true")
    p.add_argument(
        "--baseline", type=Path, default=ROOT / "runs/orchestration05-acceptance/B0"
    )
    p.add_argument("--index", type=int)
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    if a.data:
        freeze(a.out.resolve(), a.data, a.dev, a.confirmation)
    elif a.index is not None:
        worker(a.out.resolve(), a.index, a.baseline)
    else:
        batch(a.out.resolve(), a.baseline, a.workers)
