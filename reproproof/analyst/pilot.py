"""Compile a retrieval protocol into a fixed Runtime task. Models only see unlabelled inputs."""

import csv
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from ..research_runtime import ledger, scheduler
from ..task_dag import finalize
from .model import save
from .retrieval import default_ranker_version, rank_queries, conclusion, METHODS, METRICS

PUBLIC_HASHES = {
    "corpus.json": "e11e0ba156f61edb8eb0424583657e2c1b860ead75355e233fa836e54f9fbd74",
    "queries.json": "a06cd39c8c02a2004b4853668f26a8d52e67af886414d259f04cf2fb377a192c",
    "qrels.json": "6a8f2da9dbac53190c3e6925ce263400aaecad56594ba7b7a962e1d3977f0bc2",
}


def _snapshot(dataset, remote):
    from ..research_runtime.contracts import stable

    path = Path(dataset)
    data = {}
    for name, h in PUBLIC_HASHES.items():
        raw, digest = stable(path / name, 32 * 1024 * 1024)
        if remote and digest != h:
            raise ValueError("Use local profile for non-public pilot inputs")
        data[name] = raw
    return data


def _ranking_inputs(data):
    corpus, queries = (json.loads(data[k]) for k in ("corpus.json", "queries.json"))
    ids = {d["id"] for d in corpus}
    if len(ids) != len(corpus) or not 1 <= len(ids) <= 50000:
        raise ValueError("Invalid pilot corpus")
    qids = [q["id"] for q in queries]
    if not 1 <= len(qids) <= 64 or len(set(qids)) != len(qids):
        raise ValueError("Pilot query/label mismatch")
    return corpus, queries


def _evaluation_labels(raw, corpus, queries):
    labels = json.loads(raw)
    ids = {d["id"] for d in corpus}
    qids = [q["id"] for q in queries]
    if set(labels) != set(qids):
        raise ValueError("Judged query set mismatch")
    if any(not labels[q] or not set(labels[q]) <= ids for q in qids):
        raise ValueError("Unknown or empty labelled relevance set")
    return labels


def inputs(dataset, remote):
    data = _snapshot(dataset, remote)
    corpus, queries = _ranking_inputs(data)
    return corpus, queries, _evaluation_labels(data["qrels.json"], corpus, queries)


def preflight(dataset, remote):
    # The coordinator receives no evaluation values.
    inputs(dataset, remote)


def run(dataset, folder, reg, meter, pilot_limit, *, adaptive=False, retrieval_policy=None):
    policy=dict(retrieval_policy or {})
    data = _snapshot(dataset, meter.profile == "deepseek")
    corpus, all_queries = _ranking_inputs(data)
    queries = all_queries[:pilot_limit]
    if not queries:
        raise ValueError("Pilot query budget is empty")
    folder = Path(folder)
    folder.mkdir()
    # Freeze IDs, inputs and declared evaluation before any query generation.
    ranker_version = default_ranker_version()
    spec = dict(
        handler="retrieval_ablation.v1",
        ranker_version=ranker_version,
        queries=[q["id"] for q in queries],
        input_hashes={k: hashlib.sha256(raw).hexdigest() for k, raw in data.items()},
        documents=len(corpus),
        bm25={"k1": 1.5, "b": 0.75, "chunk_chars": 1200, "overlap": 150, "document_score": "max chunk"},
        rrf_k=60,
        candidate_count=50,
        discovery_depth=policy.get("candidate_depth",100),
        candidate_depth=policy.get("candidate_depth",100),candidate_channel=policy.get("candidate_channel","baseline"),
        strategy=policy.get("strategy","model"),rerank_visible_limit=policy.get("visible_limit",28 if adaptive else 32),
        snippet_chars=policy.get("snippet_chars",520),
        adaptive_rerank=adaptive,
        primary="macro ndcg10 V2 minus V1",
        missing="zero per failed arm/query",
    )
    if ranker_version == 3:
        spec["unexpanded_order"] = "whole-document BM25 with Porter tokenization within the fixed 100 candidates"
    save(folder / "protocol.json", spec)
    rankings = rank_queries(corpus, queries, meter, lambda rows: save(folder / "rankings.partial.json", rows),
                            adaptive=adaptive, version=ranker_version, **policy)
    from .presentation import cost_rows
    import shutil

    costs = cost_rows(rankings, meter.calls)
    with (folder / "costs.csv").open("x", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(costs[0]))
        w.writeheader()
        w.writerows(costs)
    save(folder / "rankings.json", rankings)
    labels = _evaluation_labels(data["qrels.json"], corpus, all_queries)
    save(folder / "labels.json", {q["id"]: labels[q["id"]] for q in queries})
    refs = {}
    with reg.db(True) as db:
        refs["corpus"] = reg.put(db, "pilot-corpus", data["corpus.json"], "corpus.json")["record"]["ref"]
    save(folder / "queries.json", queries)
    for k in ("rankings", "labels", "protocol", "queries"):
        refs[k] = reg.register(folder / (k + ".json"), k)["record"]["ref"]
    draft = {
        "tasks": [
            {
                "id": "T1",
                "kind": "experiment_execution",
                "title": "Score frozen document retrieval rankings",
                "description": "Compute paired binary judged relevance metrics for three methods",
                "depends_on": [],
                "expected_outputs": ["results"],
            }
        ],
        "open_questions": [],
    }
    plan = finalize(draft, "Evaluate retrieval under a fixed candidate and query protocol", "offline", None)
    save(folder / "plan.json", plan)
    plan_ref = reg.register(folder / "plan.json")["record"]["ref"]
    remaining = int(meter.remaining())
    if remaining < 5:
        raise ValueError("Insufficient remaining wall time to start Runtime")
    binding = dict(
        binding_schema_version=1,
        project_id=reg.project,
        plan_ref=plan_ref,
        question_resolutions=[],
        limits=dict(max_concurrency=1, timeout_seconds=min(90, remaining), max_attempts=1),
        bindings=[
            dict(
                task_id="T1",
                handler="retrieval_ablation.v1",
                inputs={k: {"artifact_ref": v} for k, v in refs.items()},
                parameters={},
            )
        ],
    )
    save(folder / "binding.json", binding)
    rid = ledger.create(reg, folder / "binding.json", "pilot-" + uuid4().hex)["run_id"]
    state = scheduler.schedule(reg, rid)
    if state["status"] != "succeeded":
        raise ValueError("Retrieval experiment did not finish: " + state["status"])
    ref = state["outputs"]["T1"]["metrics"]
    with reg.db() as db:
        result = json.loads(reg.read(db, ref))
    save(folder / "metrics.json", result)
    with (folder / "paired.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "query_id",
                "method",
                "status",
                *METRICS,
                "delta_ndcg10_vs_V0",
                "model_calls_query",
                "tokens_query",
                "seconds_query",
            ]
        )
        for row in result["rows"]:
            for method in METHODS:
                m = row["methods"][method]
                writer.writerow(
                    [
                        row["query_id"],
                        method,
                        m["status"],
                        *[m[k] for k in METRICS],
                        m["ndcg10"] - row["methods"]["V0"]["ndcg10"],
                        row["model_calls"],
                        row["tokens"],
                        row["seconds"],
                    ]
                )
    from ..paper_figures.runner import run_figure

    bars = [{"metric": k, "method": m, "value": result["macro"][m][k]} for k in METRICS for m in METHODS]
    save(folder / "chart-data.json", bars)
    figure = (
        run_figure(
            {
                "kind": "statistical",
                "provider": "offline",
                "timeout_seconds": max(1, min(45, int(meter.remaining()))),
                "data_path": str((folder / "chart-data.json").resolve()),
                "units": {"value": "score"},
                "panels": [
                    dict(
                        id="retrieval",
                        kind="grouped_bar",
                        title="Judged relevance at rank 10",
                        x="metric",
                        y="value",
                        series="method",
                        unit="score",
                        number_type="float",
                        tolerance={"atol": 0, "rtol": 0},
                        aggregate="none",
                    )
                ],
                "style": {"columns": 1, "font_family": "DejaVu Sans", "height_inches": 3.5},
                "review": {"mode": "geometry", "max_repairs": 1},
            },
            folder / "figures",
        )
        if meter.remaining() >= 2
        else {"status": "budget_exhausted"}
    )
    result_ref = dict(
        run_id=rid,
        metrics_ref=ref,
        protocol=spec,
        macro=result["macro"],
        denominator=result["denominator"],
        failures=result["failures"],
        update=conclusion(result),
        paired_csv=str(folder / "paired.csv"),
        figure_status=figure["status"],
    )
    if figure["status"] == "completed":
        shutil.copyfile(figure["artifacts"]["png"], folder / "retrieval.png")
        result_ref["figure"] = figure["artifacts"]["png"]
        result_ref["figure_ref"] = reg.register(figure["artifacts"]["png"], "pilot-figure", deps=[ref])[
            "record"
        ]["ref"]
    save(folder / "receipt.json", result_ref)
    return result_ref
