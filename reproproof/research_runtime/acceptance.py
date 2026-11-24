"""Translate private worker candidates into immutable, project-owned outputs."""

from pathlib import Path
import re
from . import bundles, evidence
from .bindings import csv_values
from .contracts import MIB, canonical, fields, now, parse, require, sha, stable, uid
from .native import BAD, agreement, protocol
from .store import dump


def table_context(run, tid):
    replay = run["bindings"][tid]
    producer = replay["inputs"]["bundle"]["task_id"]
    table = run["bindings"][producer]
    return producer, table["inputs"]["table"]["artifact_ref"], table["parameters"]


def prepare(reg, db, r, t, refs, work):
    """Deliver ordinary copies; workers need no database connection."""
    h = t["handler"]
    tid = t["task_id"]
    p = r["bindings"][tid]["parameters"]
    visible_refs = {k: v for k, v in refs.items() if k != "labels"} if h == "python.ols.v1" else refs
    req = dict(handler=h, refs=visible_refs, parameters=p)
    for port, reference in refs.items():
        if h == "python.ols.v1" and port == "labels":
            continue
        raw = reg.read(db, reference)
        if port == "bundle":
            bundles.rebuild(reg, db, reference, work / "rebuild")
            _, table, params = table_context(r, tid)
            req["protocol"] = protocol(params, table)
            require(parse((work / "rebuild/protocol.json").read_bytes()) == req["protocol"], BAD)
        else:
            name = {"table": "table.csv", "text": "text.txt"}.get(port, port + ".json")
            (work / name).write_bytes(raw)
    return req


def validate_result(reg, db, r, t, refs, work, proposal):
    """Expensive native file/parsing checks occur outside the business write lock."""
    h = t["handler"]
    tid = t["task_id"]
    p = r["bindings"][tid]["parameters"]
    for reference in refs.values():
        reg.read(db, reference)
    if h in {"numerical_project.v1", "python.ols.v1"}:
        from ..orchestration.runtime import score
        fields(proposal,"predictions",BAD)
        return {**proposal,"metrics":score(proposal["predictions"],parse(reg.read(db,refs["labels"])),parse(reg.read(db,refs["methods"])))}
    if h == "forecast_score.v1":
        from ..harness.runtime import replay
        fields(proposal,"metrics",BAD)
        expected=replay(reg.read(db,refs["table"]),parse(reg.read(db,refs["protocol"])),parse(reg.read(db,refs["forecasts"])))
        require(canonical(proposal["metrics"])==canonical(expected),BAD)
        return {"metrics":expected,"status":"computed"}
    if h == "retrieval_ablation.v1":
        from ..analyst.retrieval import evaluate_frozen
        fields(proposal,"metrics",BAD)
        expected=evaluate_frozen(*(parse(reg.read(db,refs[k])) for k in ("rankings","labels","protocol","corpus","queries")))
        require(canonical(proposal["metrics"])==canonical(expected),BAD)
        return {"metrics":expected,"status":"computed"}
    if h == "text_excerpt.v1":
        fields(proposal, "values", BAD)
        raw = reg.read(db, refs["text"])
        require(
            proposal["values"] == [evidence.locate(raw, dict(type="text_span", **s))[0] for s in p["spans"]],
            BAD,
        )
        return {}
    if h == "table_mean.v1":
        fields(proposal, "native_id", BAD)
        nid = proposal["native_id"]
        require(type(nid) is str and re.fullmatch("[a-f0-9]{32}", nid), BAD)
        files = bundles.collect(work / "native" / nid)
        receipt = bundles.inventory(nid, files)
        from ..adapters import table_summary

        require(receipt["adapter_sha256"] == sha(Path(table_summary.__file__).read_bytes()), BAD)
        case = parse(files["protocol.json"])
        require(canonical(case) == canonical(protocol(p, refs["table"])), BAD)
        mapping = parse(files["snapshot.json"])
        original = reg.read(db, refs["table"])
        require(
            files[mapping["inputs"]["table"]] == original
            and files[mapping["source"]]
            == canonical({"scope": "whole CSV, mean", "table_ref": refs["table"], **p}),
            BAD,
        )
        obs = parse(files["observation.json"])
        ver = parse(files["verification.json"])
        agreement(obs, ver, p)
        check_input = work / "table.csv"
        require(stable(check_input, 8 * MIB)[0] == original, BAD)
        require(
            canonical(table_summary.verify({"table": check_input}, case["parameters"], case["claim"], obs))
            == canonical(ver),
            BAD,
        )
        require(obs["row_count"] == len(csv_values(original, [p["column"]])), BAD)
        return dict(files=files, native_id=nid, status=ver["status"], native_kind="reproproof.engine")
    if h == "replay_table.v1":
        fields(proposal, "replay_result", BAD)
        replay = proposal["replay_result"]
        fields(replay, "run_id run_dir status reason verification_recomputed metrics", BAD)
        producer, table, params = table_context(r, tid)
        index, m = bundles.members(reg, db, refs["bundle"], "reproproof.engine")
        case = parse(reg.read(db, m["protocol.json"]))
        require(
            canonical(case) == canonical(protocol(params, table))
            and replay["run_dir"] == str(work / "rebuild")
            and replay["run_id"] == index["native_id"]
            and replay["verification_recomputed"] is True,
            BAD,
        )
        native_ver = parse(reg.read(db, m["verification.json"]))
        require(
            all(canonical(replay[k]) == canonical(native_ver[k]) for k in ("metrics", "status", "reason")),
            BAD,
        )
        agree = agreement(parse(reg.read(db, m["observation.json"])), replay, params)
        return dict(
            verification=dict(
                replay_result=replay,
                bundle_ref=refs["bundle"],
                protocol_ref=m["protocol.json"],
                table_ref=table,
                producer_run_id=r["run_id"],
                producer_task_id=producer,
                native_run_id=index["native_id"],
                observation_consistent=True,
                claim_agreement=agree,
                **params,
            ),
            status=replay["status"],
            native_id=index["native_id"],
        )
    if h == "plot_table.v1":
        fields(proposal, "task_directory", BAD)
        name = proposal["task_directory"]
        require(type(name) is str and re.fullmatch(r"paper-figure-[0-9a-f]{32}", name), BAD)
        ver = parse(reg.read(db, refs["verification"]))
        require(
            ver["table_ref"] == refs["table"]
            and ver["column"] == p["y_column"]
            and ver["unit"] == p["y_unit"]
            and ver["data_kind"] == p["data_kind"]
            and ver["observation_consistent"] is True,
            BAD,
        )
        raw = reg.read(db, refs["table"])
        nid, files = bundles.figure_files(work / "native" / name, sha(raw))
        rows = parse(files[nid + "/plot_data.json"])
        require(
            [(float(row["x_key"]), row["value"]) for row in rows]
            == sorted(csv_values(raw, [p["x_column"], p["y_column"]], True)),
            BAD,
        )
        return dict(files=files, native_id=nid, status="completed", native_kind="reproproof.paper_figures")
    fields(proposal, "value row_count checked_value", BAD)
    obs = parse(reg.read(db, refs["observation"]))
    ver = parse(reg.read(db, refs["verification"]))
    fig = parse(reg.read(db, refs["figure"]))
    replay = ver["replay_result"]
    require(
        ver["producer_run_id"] == r["run_id"]
        and ver["producer_task_id"] == r["bindings"][tid]["inputs"]["observation"]["task_id"]
        and fig["verification_ref"] == refs["verification"]
        and fig["table_ref"] == ver["table_ref"],
        BAD,
    )
    require(
        canonical(proposal)
        == canonical(
            dict(
                value=obs["value"],
                row_count=obs["row_count"],
                checked_value=replay["metrics"]["checked_value"],
            )
        ),
        BAD,
    )
    agreement(obs, replay, ver)
    return {}


def literal(text):
    fence = "~" * max(3, 1 + max((len(s) for s in re.findall("~+", text)), default=0))
    return "\n" + fence + "\n" + text + "\n" + fence + "\n"


def accept(reg, db, r, t, attempt, refs, ready):
    rid = r["run_id"]
    tid = t["task_id"]
    p = r["bindings"][tid]["parameters"]
    h = t["handler"]
    outputs = {}

    def put(slot, name, data, extra=(), staged=None):
        deps = list(dict.fromkeys([*refs.values(), *extra]))
        return reg.put(
            db, f"run:{rid}:{tid}:{slot}", data, name, plan=r["plan_ref"], deps=deps, staged=staged
        )["record"]["ref"]

    def emit(slot, name, obj, extra=()):
        outputs[slot] = put(slot, name, obj if isinstance(obj, bytes) else canonical(obj), extra)

    if h in {"numerical_project.v1", "python.ols.v1"}:
        emit("predictions","predictions.json",ready["predictions"])
        emit("metrics","metrics.json",ready["metrics"],[outputs["predictions"]])
    elif h in {"retrieval_ablation.v1","forecast_score.v1"}:
        emit("metrics","metrics.json",ready["metrics"])
    elif h == "text_excerpt.v1":
        items = [
            evidence.register(reg, db, refs["text"], dict(type="text_span", **s))["evidence"]
            for s in p["spans"]
        ]
        emit("excerpts", "excerpts.json", items)
    elif "files" in ready:
        members = []
        by_name = {}
        formal = (
            {
                "observation.json": "observation",
                "verification.json": "native_verification",
                "receipt.json": "receipt",
            }
            if h == "table_mean.v1"
            else {}
        )
        for i, (name, data) in enumerate(sorted(ready["files"].items())):
            reference = put(
                formal.get(name, "bundle:member:" + str(i)),
                Path(name).name,
                data,
                staged=ready["staged"][name],
            )
            by_name[name] = reference
            members.append(
                dict(relative_path=name, artifact_ref=reference, sha256=sha(data), size_bytes=len(data))
            )
        index = dict(
            bundle_schema_version=1,
            native_kind=ready["native_kind"],
            native_id=ready["native_id"],
            members=members,
        )
        index_bytes = canonical(index)
        require(len(index_bytes) <= MIB, BAD)
        bundle = put("bundle", "bundle_index.json", index_bytes, by_name.values())
        if h == "table_mean.v1":
            ready["native_evidence"] = dict(
                manifest_ref=by_name["manifest.json"],
                receipt_ref=by_name["receipt.json"],
                adapter_sha256=parse(ready["files"]["receipt.json"])["adapter_sha256"],
            )
            outputs.update(
                bundle=bundle,
                observation=by_name["observation.json"],
                native_verification=by_name["verification.json"],
                receipt=by_name["receipt.json"],
            )
        else:
            ready["native_evidence"] = dict(
                manifest_ref=by_name[ready["native_id"] + "/candidate-manifest.json"],
                published_ref=by_name["published.json"],
                result_ref=by_name["result.json"],
                cache_key=parse(ready["files"]["published.json"])["cache_key"],
            )
            fig = dict(
                figure_schema_version=1,
                bundle_ref=bundle,
                table_ref=refs["table"],
                verification_ref=refs["verification"],
                native_candidate_id=ready["native_id"],
                native_result_ref=by_name["result.json"],
                native_status="completed",
                native_scientific_status="technical_checks_only",
                data_kind=p["data_kind"],
                unit=p["y_unit"],
            )
            emit("figure", "figure.json", fig, [bundle, by_name["result.json"]])
    elif h == "replay_table.v1":
        ver = ready["verification"]
        emit("verification", "verification.json", ver, [ver["protocol_ref"], ver["table_ref"]])
    else:
        ver = parse(reg.read(db, refs["verification"]))
        fig = parse(reg.read(db, refs["figure"]))
        claims = []
        located = []
        links = []

        def pointer(reference, pointer):
            return evidence.register(reg, db, reference, dict(type="json_pointer", pointer=pointer))[
                "evidence"
            ]

        def claim(statement, records, relation):
            c = dict(
                claim_id=uid(),
                project_id=reg.project,
                statement=statement,
                origin="runtime_generated",
                run_id=rid,
                task_id=tid,
                attempt_id=attempt,
                created_at=now(),
                scientific_status="not_assessed",
            )
            db.execute("INSERT INTO claims VALUES(?,?,?,?)", (c["claim_id"], rid, attempt, dump(c)))
            claims.append(c)
            for e in records:
                located.append(e)
                link = dict(claim_id=c["claim_id"], evidence_id=e["evidence_id"], relation=relation)
                db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?)", tuple(link.values()))
                links.append(link)

        for e in parse(reg.read(db, refs["excerpts"])):
            saved = evidence.show(db, e["evidence_id"])
            require(saved == e and evidence.check(reg, db, e["evidence_id"])["locator_ok"], BAD)
            claim(e["selected_value"], [e], "cites")
        evs = []
        for reference, pointers in [
            (refs["observation"], ["/row_count", "/value"]),
            (
                refs["verification"],
                ["/replay_result/metrics/checked_value", "/claim_agreement", "/replay_result/status"],
            ),
            (
                ver["protocol_ref"],
                ["/claim/expected", "/claim/absolute_tolerance", "/unit", "/data_kind", "/parameters/column"],
            ),
        ]:
            evs.extend(pointer(reference, path) for path in pointers)
        n, mean, checked, agree, status, expected, tol, unit, kind, column = [
            e["selected_value"] for e in evs
        ]
        require(expected == ver["expected"] and tol == ver["absolute_tolerance"], BAD)
        claim(
            f"全表 {column} 的 n={n}，mean={mean} {unit}。Decimal 独立复算 {checked}，预设值 {expected}，绝对容差 {tol}，"
            f"重放状态 {status}。" + ("本次数据与预设值相符。" if agree else "本次数据与预设值不符。"),
            evs,
            "derived_from",
        )
        fe = [pointer(fig["native_result_ref"], p) for p in ("/status", "/scientific_status")]
        claim("图稿 " + " / ".join(e["selected_value"] for e in fe), fe, "derived_from")
        plan = parse(reg.read(db, r["plan_ref"]))
        body = [
            "# 科研工作流报告",
            literal(p["title"]),
            literal(plan["question"]),
            f"计划 {r['plan_ref']}，数据 {ver['table_ref']}，图稿 {refs['figure']}",
            "TEST FIXTURE · 合成测量" if kind == "test_fixture" else "数据标记为用户提供。",
        ]
        for c in claims:
            body.extend(
                [
                    literal(c["statement"]),
                    "引用 " + "、".join(l["evidence_id"] for l in links if l["claim_id"] == c["claim_id"]),
                ]
            )
        body.append("适用范围为该快照的全表算术均值。图稿检查仅覆盖技术呈现。")
        deps = list(dict.fromkeys(e["artifact_ref"] for e in located))
        emit("claims", "claims.json", dict(claims=claims, links=links), deps)
        emit("evidence_index", "evidence_index.json", located, deps)
        emit(
            "summary",
            "summary.json",
            dict(
                row_count=n,
                value=mean,
                checked_value=checked,
                unit=unit,
                data_kind=kind,
                expected=expected,
                absolute_tolerance=tol,
                native_status=status,
                claim_agreement=agree,
                observation_consistent=True,
                verification_recomputed=True,
                figure_status=fig["native_status"],
            ),
            deps,
        )
        emit("report", "report.md", ("\n\n".join(body) + "\n").encode(), [*deps, *outputs.values()])
    return outputs
