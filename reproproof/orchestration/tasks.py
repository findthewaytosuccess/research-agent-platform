"""Professional task handoffs over the research session's existing artifact registry."""

import csv
import json
import math
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path

from ..analyst.model import save
from ..harness.experiment import chart
from ..harness.reading import passages
from ..research_runtime import evidence
from .pi_rpc import installation, run_pi
from .runtime import digest, submit

NAME = re.compile(r"[a-z][a-z0-9_-]{0,50}")
MODULE = re.compile(r"[a-z][a-z0-9_]{0,50}\.js")


def inside(root, name):
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("Package file outside installed snapshot")
    return path


def declarations(root, manifest):
    out = []
    for name in manifest.get("research_tasks", []):
        t = json.loads(inside(root, name).read_bytes())
        if (
            not NAME.fullmatch(t["name"])
            or not isinstance(t["description"], str)
            or not isinstance(t["purpose"], str)
        ):
            raise ValueError("Invalid research task declaration")
        if not 2 <= len(t["methods"]) <= 4 or any(
            not NAME.fullmatch(k) or not isinstance(v, str) or not v
            for k, v in t["methods"].items()
        ):
            raise ValueError("Specify two to four named numerical methods")
        for n, p in t.get("seed", {}).items():
            if not MODULE.fullmatch(n):
                raise ValueError("Invalid project module")
            inside(root, p)
        for src in t.get("sources", []):
            if not all(
                isinstance(src.get(k), str) and src[k]
                for k in ("quote", "url", "title")
            ):
                raise ValueError("Incomplete source citation")
        if any(v["name"] == t["name"] for v in out):
            raise ValueError("Duplicate professional task")
        out.append(t)
    return out


def capability(task, version, root):
    try:
        installation()
        reason = None
    except ValueError as e:
        reason = str(e)
    return dict(
        kind="project",
        description=task["description"],
        executor="pi-rpc",
        task=task,
        version=version,
        base=str(root),
        available=reason is None,
        unavailable_reason=reason,
        input_schema={
            "type": "object",
            "properties": {k: {"type": "string"} for k in ("x_column", "y_column")},
            "required": ["x_column", "y_column"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "required": ["status", "completion", "method_ref", "artifacts", "gaps"],
        },
        environment="Node 22.19+ and pinned Pi/QuickJS",
        max_parallel=1,
    )


def reviewer(meter, stage, goal, spec, code, observation):
    fingerprint = digest([spec, code, observation])
    reply = meter.call(
        "independent_review." + stage,
        'Verify this particular artifact independently. Check requested algorithms, preprocessing, ablation differences, actual sample split, metric definition and unsupported causal conclusions. Do not demand full paper reproduction if expressly simplified. Unknown is not incorrect. Output {status:"supported"|"revise"|"insufficient",findings:[{requirement,location,observed,expected,evidence,impact,repair,recheck}],coverage:[strings],unchecked:[strings]}. Only request revision for a specific material discrepancy with verifiable evidence. Do not invent a discrepancy.',
        dict(
            goal=goal,
            method=spec,
            source_files=code,
            observations=observation,
            stage=stage,
            remit=(
                "Judge ONLY whether the candidate sentence in observations is correct relative to the supplied evidence in method. An accurate report that an experiment deviated from protocol is a CORRECT sentence. No additional source file is needed in this diagnostic. A contradiction is revise."
                if stage in ("diagnostic", "recheck")
                else "Judge the submitted numerical code against the reduced study requirements ONLY. Formal outputs are downstream, their absence is expected; the host handles splitting, scoring, plotting and export."
                if stage == "preflight"
                else "Judge the numerical conclusion and its limited scope. Host independently validated sample coverage."
            ),
        ),
        1900,
    )
    if reply.get("status") not in {
        "supported",
        "revise",
        "insufficient",
    } or not isinstance(reply.get("findings"), list):
        raise ValueError("Reviewer did not return a decision")
    for f in reply["findings"]:
        if not isinstance(f, dict) or not all(
            f.get(k) for k in ("observed", "expected", "evidence", "repair", "recheck")
        ):
            raise ValueError("Unsubstantiated reviewer finding")
        f.update(artifact_sha256=fingerprint, status="open")
    if reply["status"] == "revise" and not reply["findings"]:
        raise ValueError("Revision lacks evidence")
    return dict(**reply, artifact_sha256=fingerprint, stage=stage)


def method_spec(task, papers, goal, reg, folder, meter, binding, focus=None):
    sources = []
    for src in task.get("sources", []):
        sources.append(
            dict(
                title=src["title"],
                url=src["url"],
                text=src["quote"],
                start=0,
                identity="package transcription",
            )
        )
    for p in papers:
        windows = passages(p["text"], focus or goal, limit=8 if focus else 5)
        if focus:
            # A worker may name a symbol or a section whose definition precedes later ablations.
            terms = re.findall(r"\b[A-Za-z][A-Za-z0-9_-]{3,}\b", focus.lower())
            anchors = []
            for term in dict.fromkeys(terms):
                if term in {
                    "need",
                    "source",
                    "with",
                    "from",
                    "that",
                    "this",
                    "which",
                    "what",
                    "paper",
                    "exact",
                    "please",
                    "value",
                    "values",
                    "numerical",
                    "reported",
                    "current",
                    "would",
                    "give",
                    "requires",
                }:
                    continue
                matches = list(
                    re.finditer(
                        r"\b" + re.escape(term.rstrip("s")) + r"s?\b", p["text"], re.I
                    )
                )
                for match in matches[:2]:
                    start = max(0, match.start() - 150)
                    if all(abs(start - a) > 260 for a, _ in anchors):
                        anchors.append((start, p["text"][start : start + 680]))
            from .symbols import definitions

            windows = definitions(p["text"], focus + " " + goal) + anchors[:5] + windows
        for i, t in windows:
            sources.append(
                dict(
                    title=p["title"],
                    url=p.get("url"),
                    text=t,
                    start=i,
                    identity=p["ref"],
                )
            )
    if not sources:
        raise ValueError("Method requires a cited source or readable paper")
    for i, s in enumerate(sources):
        s["id"] = "E" + str(i + 1)
        path = folder / (s["id"] + ".txt")
        path.write_text(s["text"], encoding="utf8")
        ref = reg.register(path, "method-source-" + digest(s)[:16])["record"]["ref"]
        with reg.db(True) as db:
            ev = evidence.register(
                reg,
                db,
                ref,
                dict(type="text_span", char_start=0, char_end=len(s["text"])),
            )["evidence"]
        s.update(artifact=ref, evidence=ev["evidence_id"])
    reply = meter.call(
        "literature.method_spec",
        "Build implementation requirements. Return {requirements:[{text,source_id,quote}],choices:[strings],simplifications:[strings],blocking:[strings]}. Every claimed paper requirement needs a literal contiguous quote and a supplied E id. Treat task-specific instructions as implementation choices; preserve unresolved uncertainties. The goal is a reduced numerical study, not full paper benchmark replication.",
        dict(
            goal=goal,
            requested_methods=task["methods"],
            sources=sources,
            clarification=focus,
            verified_host_inputs=binding,
            execution="QuickJS pure numerical modules; CPU. Host supplies training and official score. Only genuinely missing scientific requirements block a reduced study.",
        ),
        1600,
    )
    reqs = []
    for r in reply.get("requirements", []):
        s = next((s for s in sources if s["id"] == r.get("source_id")), None)
        if (
            s
            and isinstance(r.get("quote"), str)
            and len(r["quote"]) >= 4
            and r["quote"] in s["text"]
        ):
            reqs.append(
                dict(
                    id=f"R{len(reqs) + 1}",
                    text=r["text"],
                    quote=r["quote"],
                    source=s["id"],
                    evidence=s["evidence"],
                )
            )
    if not reqs:
        raise ValueError("No grounded implementation requirement")
    return dict(
        goal=goal,
        purpose=task["purpose"],
        methods=task["methods"],
        requirements=reqs,
        sources=sources,
        choices=reply.get("choices", []),
        simplifications=task.get("simplifications", [])
        + reply.get("simplifications", []),
        blocking=task.get("missing", []) + reply.get("blocking", []),
        protocol=dict(
            split=f"first floor({binding.get('train_fraction',0.8)}*N) rows for training, remaining rows held out in input order",
            research_state=binding.get("research_state",{}),
            metrics=["MAE", "RMSE"],
            primary=binding.get("primary","MAE"),
            seed=0,
        ),
    )


def package_project(folder):
    dest = folder / "project.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_file() and p != dest:
                z.write(p, p.relative_to(folder).as_posix())
    return dest


def delegate(
    cap,
    args,
    rows,
    meta,
    papers,
    goal,
    reg,
    attempt,
    meter,
    sid,
    review=True,
    cancel=None,
):
    from contextlib import closing
    import sqlite3

    with closing(
        sqlite3.connect(Path(attempt) / "task-lock.sqlite", timeout=0.2)
    ) as lock:
        lock.execute("BEGIN IMMEDIATE")
        return _execute(
            cap,
            args,
            rows,
            meta,
            papers,
            goal,
            reg,
            attempt,
            meter,
            sid,
            review,
            cancel,
        )


def _execute(
    cap, args, rows, meta, papers, goal, reg, attempt, meter, sid, review, cancel
):
    installation()
    attempt = Path(attempt)
    cache = attempt / "task-result.json"
    task = cap["task"]
    key = digest(
        [
            cap["version"],
            task,
            args,
            meta["sha256"],
            goal,
            [(p["id"], digest(p["text"])) for p in papers],
            review,
        ]
    )
    snapshot=getattr(meter,"conversation_state",{})
    if snapshot:key=digest([key,snapshot])
    if cache.is_file():
        record = json.loads(cache.read_bytes())
        if record["input_sha256"] != key:
            raise ValueError("New inputs require a new task revision")
        return record
    task_id = uuid.uuid5(uuid.NAMESPACE_URL, sid + str(attempt) + key).hex
    work = attempt / "handoff"
    work.mkdir(exist_ok=True)
    sequence = []
    artifacts = {}
    methods = list(task["methods"])
    started = time.monotonic()
    if not (attempt / "task-context.json").is_file():
        save(
            attempt / "task-context.json",
            dict(
                session=sid,
                capability_version=cap["version"],
                task_name=task["name"],
                research_state=snapshot,
                arguments=args,
                goal=goal,
                meta_sha256=meta["sha256"],
                input_sha256=key,
                review=review,
                profile=meter.profile,
                limits=meter.limit,
                materials=[p["ref"] for p in papers],
                budget_at_start=meter.summary(),
                started_at=time.time(),
            ),
        )

    def hand(role, name, value, parents=()):
        path = work / (name + ".json")
        save(path, value)
        ref = reg.register(
            path, "task-" + task_id[:12] + "-" + name, deps=list(dict.fromkeys(parents))
        )["record"]["ref"]
        sequence.append(
            dict(
                role=role,
                task_id=task_id + "/" + name,
                parents=list(parents),
                artifact=ref,
                sha256=digest(value),
            )
        )
        artifacts[name] = ref
        save(work / "tasks.json", sequence)
        return ref

    from .holdout import split_inputs

    from ..conversation_protocol import settings
    state_snapshot=getattr(meter,"conversation_state",{})
    fraction,primary=settings(state_snapshot)
    data, labels = split_inputs(rows, args, meta, reg.root.parent.parent.parent,fraction)
    raw = data["train"]
    cut = len(raw)
    if not all(math.isfinite(v) for row in raw for v in row) or not all(
        math.isfinite(v) for v in data["x"] + labels
    ):
        raise ValueError("Nonfinite input")
    subtask = hand(
        "coordinator",
        "request",
        dict(
            session=sid,
            task=task_id,
            input_sha256=key,
            goal=goal,
            data=meta,
            version=cap["version"],
            schema=cap["output_schema"],
            executor=cap["executor"],
            research_state=state_snapshot,
            budget=meter.limit,
        ),
    )
    methodpath = work / "method-v1.json"
    binding = dict(
        columns=args,
        source=meta,
        rows=len(rows),
        train_rows=cut,
        holdout_rows=len(rows) - cut,
        train_fraction=fraction,primary=primary,research_state=state_snapshot,
        split=f"supplied order, first floor({fraction}*n) for training",
        metrics=["MAE", "RMSE"],
        ready=True,
    )
    spec = (
        json.loads(methodpath.read_bytes())
        if methodpath.exists()
        else method_spec(task, papers, goal, reg, work, meter, binding)
    )
    mref = hand("literature", "method-v1", spec, [subtask])
    save(attempt / "method-spec.json", spec)
    stage = "method"
    deliverables = False
    verified = False
    supported = False
    metrics = {}
    gaps = []
    updates = []
    try:
        if spec["blocking"] and papers:
            focus = " ".join(map(str, spec["blocking"]))
            spec = method_spec(task, papers, goal, reg, work, meter, binding, focus)
            mref = hand("literature", "method-supplement", spec, [mref])
        if spec["blocking"]:
            raise ValueError("Missing method conditions: " + str(spec["blocking"]))
        fix = ""
        prev = None
        last_review = None
        for v in range(1, 4):
            current = work / f"v{v}"
            current.mkdir(exist_ok=True)
            src = current / "source"
            src.mkdir(exist_ok=True)
            for n, path in task.get("seed", {}).items():
                if not (src / n).exists():
                    shutil.copyfile(inside(Path(cap["base"]), path), src / n)
            if prev:
                for f in prev.glob("*.js"):
                    shutil.copy2(f, src / f.name)
            devcut = max(3, min(cut - 2, int(0.75 * cut)))
            save(
                src / "development.json",
                dict(
                    train=data["train"][:devcut],
                    x=[x for x, y in raw[devcut:cut]],
                    reference_y=[y for x, y in raw[devcut:cut]],
                ),
            )
            prompt = (
                "Inspect actual project files. Implement all named methods and separate fit/model code from main.js. Pure CommonJS: main.js exports {predict}; predict(train,x) receives [[number,number],...] training pairs and test features [number,...]. Return {exactMethodId:[finite numbers ...]} for EVERY method. No Node libraries or file I/O in guest. Keep standardization and fit confined to training pairs. Use test_project and fix any mismatch. Cite R ids in implementation comments. If a genuinely blocking paper condition needs rereading, explain NEED_SOURCE with the precise question. Goal and protocol: "
                + json.dumps(spec, ensure_ascii=False)
                + "\nRevision evidence: "
                + fix
            )
            stage = "coding"
            receipt = current / "code.json"
            if receipt.exists():
                code = json.loads(receipt.read_bytes())
            else:
                result = run_pi(
                    current,
                    prompt,
                    meter,
                    str(uuid.uuid5(uuid.NAMESPACE_DNS, task_id + str(v))),
                    cancel,
                )
                if not review and result.get("status") == "settled":
                    result = run_pi(
                        current,
                        "Self-review the submitted project against the exact method and split in our previous conversation. Inspect both modules, fix any semantic discrepancy, run test_project again and report limitations.",
                        meter,
                        str(uuid.uuid5(uuid.NAMESPACE_DNS, task_id + str(v))),
                        cancel,
                    )
                if "NEED_SOURCE:" in result.get("message", "") and v < 3:
                    focus = result["message"].split("NEED_SOURCE:", 1)[1]
                    spec = method_spec(
                        task, papers, goal, reg, work, meter, binding, focus
                    )
                    mref = hand("literature", f"method-v{v + 1}", spec, [mref])
                    fix = focus
                    prev = src
                    if spec["blocking"]:
                        gaps.extend(spec["blocking"])
                        break
                    continue
                code = {
                    f.name: f.read_text(encoding="utf8")
                    for f in sorted(src.glob("*.js"))
                }
                if (
                    "main.js" not in code
                    or len(code) < 2
                    or not any(
                        e["tool"] == "test_project" and '"success":true' in e["result"]
                        for e in result["events"]
                    )
                ):
                    raise ValueError(
                        "Pi did not deliver multiple modules and a successful development run"
                    )
                save(receipt, code)
            cref = hand(
                "coding",
                f"code-v{v}",
                dict(
                    modules=code,
                    code_sha256=digest(code),
                    revision=v,
                    requirement_map={
                        r["id"]: [n for n, s in code.items() if r["id"] in s]
                        for r in spec["requirements"]
                    },
                    executor="pi-rpc",
                ),
                [mref] + ([last_review] if last_review else []),
            )
            save(attempt / "method-spec.json", spec)
            save(
                attempt / "code-submission.json",
                json.loads((work / f"code-v{v}.json").read_bytes()),
            )
            deliverables = True
            if review:
                check = reviewer(
                    meter,
                    "preflight",
                    goal,
                    spec,
                    code,
                    {
                        "split": spec["protocol"],
                        "frozen_host_binding":binding,
                        "development_receipt": json.loads(
                            (current / "pi-receipt.json").read_bytes()
                        )["events"][-1:],
                    },
                )
                last_review = hand("review", f"precheck-v{v}", check, [cref, mref])
                updates.append(check)
                if check["status"] != "supported":
                    if v == 3 or check["status"] == "insufficient":
                        gaps.append(check)
                        break
                    prev = src
                    fix = json.dumps(check, ensure_ascii=False)
                    continue
            stage = "execution"
            run = submit(
                reg, current / "runtime", code, data, labels, methods, meter.remaining()
            )
            metrics = run["metrics"]
            pr = run["predictions"]
            verified = True
            rref = hand(
                "experiment", f"result-v{v}", run, [cref, mref, *run["refs"].values()]
            )
            winner = min(metrics, key=lambda k: metrics[k][primary])
            # The frozen version in spec is also presented to the independent reviewer.
            statement = (
                "在冻结的留出样本中，"
                + winner
                + f" 的 {primary} 达到最小值。该结果只描述本次划分。"
            )
            if review:
                check = reviewer(
                    meter,
                    "final",
                    goal,
                    spec,
                    code,
                    dict(metrics=metrics, statement=statement, n=len(labels),frozen_host_binding=binding,state_version=state_snapshot.get("state_version")),
                )
                last_review = hand("review", f"postcheck-v{v}", check, [cref, rref])
                updates.append(check)
                if check["status"] != "supported":
                    if v < 3 and check["status"] == "revise":
                        prev = src
                        fix = json.dumps(check, ensure_ascii=False)
                        continue
                    gaps.append(check)
            bundle = attempt / "delivery"
            bundle.mkdir(exist_ok=True)
            source = bundle / "source"
            source.mkdir(exist_ok=True)
            for n, s in code.items():
                (source / n).write_text(s, encoding="utf8")
            for n, val in dict(
                data=data,
                labels=labels,
                predictions=pr,
                metrics=metrics,
                method=spec,
                review=updates,
                receipt=run,
            ).items():
                save(bundle / (n + ".json"), val)
            save(
                bundle / "run-spec.json",
                dict(
                    code_sha256=digest(code),
                    module_hashes={n: digest(s) for n, s in code.items()},
                    data_sha256=digest([data, labels]),
                    predictions_sha256=digest(pr),
                    methods=methods,
                    environment="Node 24 / quickjs-wasi 3.6.2",
                    method_ref=mref,
                    code_ref=cref,
                    protocol=spec["protocol"],
                ),
            )
            (bundle / "README.md").write_text(
                "From the ReproProof checkout with the pinned project dependencies installed: python scripts/replay_research_project.py --package <project.zip> --rerun\n",
                encoding="utf8",
            )
            for f in Path(cap["base"]).rglob("*"):
                if f.is_file() and (
                    "license" in f.name.lower() or "notice" in f.name.lower()
                ):
                    (bundle / ("source-" + f.name)).write_bytes(f.read_bytes())
            with (bundle / "predictions.csv").open("w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["row", "x", "actual", *methods])
                for i, y in enumerate(labels):
                    writer.writerow(
                        [cut + i, data["x"][i], y, *[pr[m][i] for m in methods]]
                    )
            chart(
                bundle,
                [dict(method=k, MAE=m["MAE"]) for k, m in metrics.items()],
                "method",
                "MAE",
            )
            for n in (
                "predictions.csv",
                "comparison.pdf",
                "comparison.svg",
                "comparison.png",
            ):
                shutil.copy2(bundle / n, attempt / n)
            save(bundle / "handoffs.json", sequence)
            save(bundle / "usage.json", meter.summary())
            with (bundle / "plot-data.csv").open("w", encoding="utf8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["method", "MAE", "RMSE"])
                for name, values in metrics.items():
                    writer.writerow([name, values["MAE"], values["RMSE"]])
            shutil.copy2(
                Path(__file__).with_name("render_metrics.py"),
                bundle / "render_metrics.py",
            )
            shutil.copy2(package_project(bundle), attempt / "project.zip")
            supported = not gaps
            break
    except (ValueError, OSError, KeyError, TypeError) as e:
        gaps.append({"stage": stage, "reason": str(e)[:500]})
    result = dict(
        status="completed" if supported else "partial",
        session=sid,
        task_id=task_id,
        input_sha256=key,
        method_ref=mref,
        research_state_version=snapshot.get("state_version"),source_message=snapshot.get("source_message"),
        artifacts=artifacts,
        metrics=metrics,
        completion=dict(
            executor_ended=True,
            code_delivered=deliverables,
            formal_verified=verified,
            goal_met=supported,
            independent_review=review,
        ),
        gaps=gaps,
        elapsed=time.monotonic() - started,
        usage=meter.summary(),
    )
    save(attempt / "review-findings.json", updates)
    if (attempt / "delivery/run-spec.json").is_file():
        shutil.copy2(attempt / "delivery/run-spec.json", attempt / "run-spec.json")
    save(cache, result)
    return result
