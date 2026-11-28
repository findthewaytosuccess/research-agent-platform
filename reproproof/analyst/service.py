"""Versioned research outputs over the existing library, model adapter and artifact registry."""

from contextlib import closing
import copy
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid

from ..library import LiteratureLibrary
from ..papers import same_publication
from ..research_runtime.store import Registry
from . import materials, pilot
from .presentation import project, write_tables
from .model import Meter, BudgetError, limits, save


RELATIONS = {"comparable_agreement", "comparable_conflict", "different_conditions", "insufficient_evidence"}
DEFAULT_SCOPE = {"domains": [], "year_from": None, "year_to": None}


def load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def configured(value, root):
    if not isinstance(value, dict):
        raise ValueError("Invalid research request")
    if value.get("mode") in {"research_and_pilot", "harness"} and not value.get("pilot_dataset"):
        dataset = Path(root).resolve() / "benchmarks" / "scifact"
        if (dataset / "qrels.json").is_file():
            value = {**value, "pilot_dataset": str(dataset)}
    if value.get("model_profile") not in (None, "", "auto"):
        return value
    ids = value.get("materials", [])
    if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids):
        raise ValueError("Invalid materials")
    private = any(not x.startswith("library:") for x in ids)
    if (ids or value.get("corpus_ref")) and not private:
        lib = LiteratureLibrary(Path(root) / "library.sqlite")
        private = any(not (lib.get(x[8:]) or {}).get("public") for x in ids)
        if value.get("corpus_ref"):
            private = private or any(
                not v.get("public") for v in lib.list(collection=value["corpus_ref"].partition(":")[2])
            )
    if isinstance(value.get("harness"),dict) and value["harness"].get("dataset"):
        from ..harness.catalog import Catalog
        private = private or not Catalog(root).datasets().get(value["harness"]["dataset"],{}).get("public")
    from ..auth.access import active_access, provider_for
    if active_access.get() is not None:
        return {**value, "model_profile": provider_for(value.get("model_profile") or "auto")}
    public_service = bool(os.getenv("DEEPSEEK_API_KEY") or os.getenv("DEEPSEEK_APIKEY"))
    return {**value, "model_profile": "deepseek" if public_service and not private else "local"}


def request(value):
    keys = {
        "schema_version",
        "conversation_state",
        "question",
        "model_profile",
        "materials",
        "corpus_ref",
        "constraints",
        "scope",
        "mode",
        "corpus_mode",
        "budget",
        "pilot_dataset",
        "harness",
    }
    if not isinstance(value, dict) or set(value) - keys:
        raise ValueError("Unknown ResearchRequest fields")
    req = dict(
        schema_version=1,
        materials=[],
        constraints={},
        scope=DEFAULT_SCOPE.copy(),
        mode="research",
        corpus_mode="online",
        budget={},
        model_profile="local",
        **{},
    )
    req.update(value)
    if (
        type(req["schema_version"]) is not int
        or req["schema_version"] != 1
        or not isinstance(req.get("question"), str)
        or not 1 <= len(req["question"].strip()) <= 16000
    ):
        raise ValueError("Invalid research question")
    if (
        req["mode"] not in ("research", "research_and_pilot", "harness")
        or req["corpus_mode"] not in ("provided", "online", "hybrid")
        or req["model_profile"] not in ("local", "deepseek")
    ):
        raise ValueError("Invalid research mode or profile")
    if (
        not isinstance(req["materials"], list)
        or len(req["materials"]) > 30
        or not all(isinstance(x, str) and 0 < len(x) < 1000 for x in req["materials"])
    ):
        raise ValueError("Invalid materials")
    cfg = req.get("harness", {})
    if not isinstance(cfg,dict) or type(cfg.get("project_review",True)) is not bool or set(cfg)-{"tools","skills","servers","dataset","adaptive_rerank","project_review","retrieval_policy"}:
        raise ValueError("Invalid research capabilities configuration")
    for key in ("tools","skills","servers"):
        if not isinstance(cfg.get(key,[]),list) or len(cfg.get(key,[]))>20 or any(not isinstance(v,str) for v in cfg.get(key,[])):
            raise ValueError("Invalid capability selection")
    policy=cfg.get("retrieval_policy",{})
    if (not isinstance(policy,dict) or set(policy)-{"candidate_channel","candidate_depth","visible_limit","snippet_chars","strategy"}
        or policy.get("candidate_channel","baseline") not in ("baseline","entity","latent")
        or policy.get("strategy","model") not in ("model","fused")
        or any(type(policy.get(k,v)) is not int or not lo<=policy.get(k,v)<=hi for k,v,lo,hi in
            (("candidate_depth",100,50,200),("visible_limit",32,1,50),("snippet_chars",520,80,1200)))):
        raise ValueError("Invalid retrieval policy")
    if type(cfg.get("adaptive_rerank",False)) is not bool:
        raise ValueError("Invalid adaptive rerank selection")
    if req["corpus_mode"] == "provided" and req["mode"] != "harness" and not (req["materials"] or req.get("corpus_ref")):
        raise ValueError("Select materials or a library collection")
    if (
        not isinstance(req["constraints"], dict)
        or not isinstance(req["scope"], dict)
        or set(req["scope"]) - set(DEFAULT_SCOPE)
    ):
        raise ValueError("Invalid research scope")
    req["scope"] = {**DEFAULT_SCOPE, **req["scope"]}
    domains = req["scope"]["domains"]
    if (
        not isinstance(domains, list)
        or len(domains) > 12
        or any(not isinstance(d, str) or not d.strip() or len(d) > 180 for d in domains)
    ):
        raise ValueError("Invalid study domains")
    if req.get("corpus_ref") is not None and not isinstance(req["corpus_ref"], str):
        raise ValueError("Invalid library reference")
    for k in ("year_from", "year_to"):
        y = req["scope"][k]
        if y is not None and (type(y) is not int or not 1000 <= y <= 2999):
            raise ValueError("Invalid year")
    if (req["scope"]["year_from"] or 0) > (req["scope"]["year_to"] or 3000):
        raise ValueError("Invalid year range")
    if len(json.dumps([{k:v for k,v in req["constraints"].items() if k!="followup"}, req["scope"]])) > 5000:
        raise ValueError("Research constraints too large")
    req["budget"] = limits(req["budget"])
    return req


def _root(root, sid):
    if not isinstance(sid, str) or not re.fullmatch(r"[a-f0-9]{32}", sid):
        raise ValueError("Invalid session ID")
    return Path(root).resolve() / "deep-research" / sid


def result_view(saved):
    if saved.get("result_schema_version",1)>=2:return saved
    return {**saved,"legacy_goal_status":saved.get("goal_status"),"goal_status":"unknown",
            "execution_status":"unknown","evidence_checks":{"label_supported":None}}


def get_research(root, sid):
    folder = _root(root, sid)
    ptr = load(folder / "latest.json")
    return result_view(load(folder / ptr["revision"] / "research_summary.json"))


def _short_cards(cards):
    return [
        {
            "id": pid,
            "title": c["title"],
            "level": c["access_level"],
            "unknown": c["unknown"],
            "facts": {k: [v["value"], pid + "." + k] for k, v in c["facts"].items()},
        }
        for pid, c in cards.items()
    ]


def _rows(v, k):
    rows = v.get(k, [])
    if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
        raise ValueError("Invalid model rows")
    return rows


def _sources(req, root):
    refs = list(req["materials"])
    if req.get("corpus_ref"):
        prefix, sep, name = req["corpus_ref"].partition(":")
        if prefix != "collection" or not name:
            raise ValueError("Use collection:<library collection>")
        refs.extend(
            "library:" + r["id"]
            for r in LiteratureLibrary(Path(root) / "library.sqlite").list(collection=name)
        )
    docs = [materials.resolve(x, root, req["model_profile"]) for x in dict.fromkeys(refs)]
    if any(not d.get("public") for d in docs) and req["corpus_mode"] != "provided":
        raise ValueError("Private materials require provided corpus mode")
    return docs


def _render(state):
    from html import escape

    # Keep quoted/model-supplied prose literal in Markdown. Only this renderer emits links.
    def prose(v):
        if isinstance(v, str):
            return (
                escape(v, quote=False)
                .replace("\\", "\\\\")
                .replace("[", "\\[")
                .replace("]", "\\]")
                .replace(chr(96), "\\" + chr(96))
            )
        if isinstance(v, list):
            return [prose(x) for x in v]
        if isinstance(v, dict):
            return {k: prose(x) for k, x in v.items()}
        return v

    from .literature_view import collection_answer, is_collection
    answer = state["findings"].get("answer", "资料不足。")
    method_review = state.get("method_review") or {}
    if method_review.get("comparison") and not state.get("pilot"):
        from ..method_comparison import format_methods
        rendered_answer = format_methods(method_review["comparison"])
        if method_review.get("gap"):
            rendered_answer += "\n\n还需核对：" + prose(method_review["gap"])
    elif state.get("papers") and is_collection(state["request"]) and not state.get("pilot"):
        rendered_answer = collection_answer(answer, state["papers"], prose=prose,
                                           escape_html=lambda text: escape(text, quote=False))
    else:
        rendered_answer = prose(answer)
    state = prose(state)
    lines = [
        "# " + state["request"]["question"],
        "",
        rendered_answer,
        "",
        "## 方法与适用条件",
        "",
    ]

    decision=state.get("decision") or {}
    if decision.get("stance")=="unanswerable" and decision.get("reviewed_documents"):
        lines+=["","## 审阅范围",""]
        for paper in decision["reviewed_documents"]:
            lines.append("- "+str(paper.get("title") or paper["id"])+" · "+str(paper.get("access_level") or ""))
        for field,label in (("citations","作者明确说明的限制"),("review_context","核对过的背景段落")):
            for span in decision.get(field,[]):
                eid=span.get("evidence_id")
                source=f"[原文](evidence.md#e-{eid})" if eid else str(span["source"])
                lines.append(f"- {label} · {source} · 字符 {span['start']}–{span['end']}")
        lines.append("")

    if state.get("study"):
        origin = state["study"]
        lines += [f"[原始文献研究 · {origin['revision']}](../../{origin['session_id']}/{origin['revision']}/research_report.md)", ""]

    def citation(key):
        pid, _, field = key.rpartition(".")
        fact = state["papers"].get(pid, {}).get("facts", {}).get(field)
        return "[出处](evidence.md#e-" + fact["evidence_id"] + ")" if fact else ""

    lines.extend(["[逐论文的机制、划分、评价定义、基线、预算和结果](comparison.csv)", ""])
    if state.get("method_review"):
        lines.extend(["[逐篇方法、原文位置与核读记录](method-comparison.json)", ""])
    if state.get("has_claim_audit"):
        lines.extend(["[逐条主张、原文及适用条件核验](claim_support.json)", ""])
    for rel in state["comparison"]:
        lines.extend(
            [f"- **{rel['relation']}** · {rel['reason']} " + " ".join(citation(s) for s in rel["sources"])]
        )
    for title, key in [("研究判断", "claims"), ("待补证据", "gaps")]:
        lines += ["", "## " + title, ""]
        for row in state["findings"].get(key, []):
            lines.append("- " + row["text"] + " " + " ".join(citation(s) for s in row.get("sources", [])))
    lines += ["", "## 可检验方向", ""]
    for h in state["hypotheses"].get("retained", []):
        lines.extend(
            [
                "### " + h["id"] + " · " + h["intervention"],
                h["mechanism"],
                "预测：" + h["prediction"],
                "削弱条件：" + h["falsifier"],
                "竞争解释：" + h["rival"],
                h["test"],
                " ".join(citation(k) for k in h["sources"]),
                "",
            ]
        )
    if state.get("study_feedback"):
        lines += ["", "## 假设的实测回执", ""]
        for event in state["study_feedback"]:
            lines.append(f"- {event['study_key']} · {event['update']['statement']} "
                         f"（研究版本 {event['parent_revision']}，指标工件 {event['metrics_ref']}）")
    p = state.get("protocol") or {}
    if p:
        lines += [
            "## 实验协议",
            "",
            p["research_question"],
            "执行条件：" + p["execution_readiness"],
            "主指标：" + p["primary_metric"],
            "对照：" + p["controls"],
            "缺项：" + str(p["missing"]),
        ]
    if state.get("pilot"):
        result = state["pilot"]
        lines += [
            "",
            "## 实际检索实验",
            "",
            result["update"]["statement"],
            "",
            "| 方法 | Recall@10 | MRR@10 | nDCG@10 |",
            "|---|---:|---:|---:|",
        ]
        for m, row in result["macro"].items():
            lines.append(f"| {m} | {row['recall10']:.4f} | {row['mrr10']:.4f} | {row['ndcg10']:.4f} |")
        lines += [
            "",
            "结果引用 "
            + result["metrics_ref"]
            + "。[逐题数据](pilot/paired.csv) · [逐题模型代价](pilot/costs.csv)",
        ]
        if result.get("figure"):
            lines += ["", "![检索策略对照](pilot/retrieval.png)"]
        lines += ["", "### 试验前的文献判断", state["findings"].get("literature_only_answer", "")]
    if state.get("harness"):
        lines.extend(["", "## 研究工具与实际观察", ""])
        for r in state["harness"]["actions"]:
            lines.append("- " + r["tool"] + " · " + r["status"] + " · " + str(r.get("summary") or r.get("reason","")))
        lines.extend(["","[逐步实验记录](experiment/trace.json)"])
    lines += ["", "## 材料", ""]
    for c in state["papers"].values():
        lines.append("- " + c["title"] + " · " + c["access_level"] + " " + (c.get("url") or "本地资料"))
    if state["errors"]:
        lines += ["", "执行缺口：" + ", ".join(state["errors"])]
    return "\n".join(lines) + "\n"


def merge_document(pool,new):
    rank={"metadata":0,"abstract":1,"fulltext":2}
    for i,existing in enumerate(pool):
        same_id=existing.get("id")==new.get("id") or same_publication(existing,new)
        if not same_id:continue
        def version(d):
            ar=str(d.get("arxiv_id") or "")
            return (ar.split("v")[-1] if re.search(r"v\d+$",ar) else None,d.get("version"))
        if version(existing)!=version(new):return  # Explicit current material wins when manifestations differ.
        if rank.get(new.get("access_level"),-1)>rank.get(existing.get("access_level"),-1) and new.get("text"):
            pool[i]=new
        return
    pool.append(new)

def design_protocol(req, chosen, pilot_relevant, context, meter, papers):
    evidence = {}
    for key in chosen["sources"]:
        paper, _, field = key.rpartition(".")
        fact = papers.get(paper, {}).get("facts", {}).get(field)
        if fact is None:
            raise ValueError("selected_hypothesis_needs_updated_evidence")
        evidence[key] = {"value": fact["value"], "quote": fact["quote"], "evidence_id": fact["evidence_id"]}
    capability = dict(tool="retrieval_ablation.v1", V0="original query BM25",
                      V1="two lexical expansions and reciprocal rank fusion",
                      V2="LLM reranking on exactly the V1 candidates",
                      scoring="per-query scores and sample mean nDCG@10 delta, no significance test",
                      dataset_available=bool(req.get("pilot_dataset")))
    protocol = meter.call(
        "design_experiment",
        "Return JSON {research_question,primary_explanation,rival,data_version,split,intervention,controls,ablations,randomness,budget,primary_metric,secondary_metrics,support_if,weaken_if,steps,outputs,implementation,missing,tool}. tool is retrieval_ablation.v1 ONLY if the selected hypothesis is directly tested by comparing original-query BM25, expansion+RRF and reranking SAME candidates. Otherwise tool=null; missing must describe concrete unimplemented capabilities/data. Honor user constraints.",
        dict(**context, hypothesis=chosen, extracted_evidence=evidence, installed_experiment=capability,
             phase="Design the protocol now. Execution can be deferred. These papers have already been read.",
             available_dataset=bool(req.get("pilot_dataset"))),
        980,
    )
    supported = (
        protocol.get("tool") == "retrieval_ablation.v1" and pilot_relevant
    )
    ready = "requires_data" if supported else "requires_implementation"
    if supported and req.get("pilot_dataset"):
        pilot.preflight(req["pilot_dataset"], meter.profile == "deepseek")
        ready = "ready"
    for k in ("research_question", "controls", "primary_metric", "missing"):
        if k not in protocol:
            raise ValueError("incomplete_protocol")
    protocol.update(hypothesis_id=chosen["id"], execution_readiness=ready)
    if ready == "ready":
        protocol["operational_prediction"] = (
            "Predeclared subtest: V2 minus V1 macro nDCG@10 > 0 on the frozen labelled queries. Zero is inconclusive. Other mechanism claims require separate experiments."
        )
        protocol["implementation"] = "retrieval_ablation.v1"
    return protocol


def _execute(req, root, sid, previous=None, instruction="", selected=None, progress=None, meter=None):
    docs = _sources(req, root)
    folder = _root(root, sid)
    folder.mkdir(parents=True, exist_ok=previous is not None)
    reg = Registry(folder / "registry", "analyst-" + sid)
    if not reg.root.exists():
        reg.init()
    meter = meter or Meter(req["model_profile"], req["budget"])
    old = previous or {}
    revision = "rev-" + uuid.uuid4().hex[:12]
    dest = folder / revision
    dest.mkdir()
    texts = folder / "documents"
    texts.mkdir(exist_ok=True)
    s = dict(
        session_id=sid,
        revision=revision,
        parent=old.get("revision"),
        request=req,
        status="running",
        actions=[],
        errors=[],
        brief={},
        papers={},
        comparison=[],
        findings={},
        hypotheses={},
        protocol={},
        pilot=None,
        reused=[],
        new_readings=[],
    )

    def action(kind, gap, inputs, expected, actual, reason):
        a = dict(action=kind, subquestion=gap, inputs=inputs, expected=expected, gained=actual, reason=reason)
        s["actions"].append(a)
        save(dest / "progress.json", s["actions"])
        if progress:
            progress(a)

    goal = req["question"]
    context = dict(
        question=goal,
        constraints=req["constraints"],
        scope=req["scope"],
        followup=instruction,
        selected=selected,
    )
    snapshot = req.get("conversation_state") or {}
    if snapshot.get("project_memory"):
        context["project_defaults"] = [v["body"] for v in snapshot["items"] if v["kind"] == "project_rule"]
        context["historical_project_leads"] = snapshot["project_memory"]["recalled"]
        context["current_chat_conditions"] = [v["body"] for v in snapshot["items"] if v["kind"] in {"decision","constraint"}]
    if req["scope"]["domains"]:
        context["domains"] = req["scope"]["domains"]

    def add_docs(pool, found):
        for d in found:
            year = d.get("year")
            if (req["scope"]["year_from"] or req["scope"]["year_to"]) and (
                not year or not (req["scope"]["year_from"] or 0) <= year <= (req["scope"]["year_to"] or 3000)
            ):
                continue
            merge_document(pool,d)

    pool = []
    add_docs(pool, docs)
    if previous:
        for v in load(folder / old["revision"] / "corpus.json"):
            card=old.get("papers",{}).get(v["id"],{})
            fingerprint=card.get("sha256") or v.get("acquired_text_sha256")
            if v.get("access_level")=="fulltext" and fingerprint and hashlib.sha256(v["text"].encode()).hexdigest()!=fingerprint:continue
            if v.get("access_level")=="fulltext" and not fingerprint and any(d["id"]==v["id"] for d in pool):continue
            add_docs(pool, [v])

    if req["mode"] == "harness":
        from ..harness.loop import execute
        execute(req,root,s,dest,reg,pool,meter,action,previous,selected_id=selected)
        s["report"]=str(dest/"research_report.md")
        project(s)
        save(dest/"progress.json", s["actions"])
        return _publish(s,folder,dest,reg,pool)

    def read_one(paper, focus, extend=False):
        oldcard = s["papers"].get(paper["id"]) if extend else old.get("papers", {}).get(paper["id"])
        same_reading = oldcard and any(v["focus"] == focus for v in oldcard["coverage"])
        if (
            oldcard
            and (not extend or same_reading)
            and oldcard["sha256"] == hashlib.sha256(paper["text"].encode()).hexdigest()
        ):
            s["papers"][paper["id"]] = oldcard
            if paper["id"] not in s["reused"]:
                s["reused"].append(paper["id"])
            return
        card = materials.read_card(paper, focus, meter, reg, texts, oldcard if extend else None)
        s["papers"][paper["id"]] = card
        s["new_readings"].append(paper["id"])
        action(
            "read_sections", focus, [paper["id"]], "查找方法、口径和条件", list(card["facts"]), paper["title"]
        )

    try:
        brief = meter.call(
            "coordinator",
            "Decompose into 3–6 concise distinct research subquestions in an array subquestions of strings, 3 diverse English queries (review,original methods,limits) as string array queries. For an existing QA request preserve its answer format. Return fields subquestions,queries,focus (a short English section retrieval query), wants_design (boolean), pilot_relevant (boolean, true only if asking about scholarly document retrieval strategies).",
            dict(**context, stage="You are already running the literature study. Judge pilot_relevant by scientific applicability, including when execution is deferred until the researcher selects a hypothesis."),
            640,
        )
        if (
            not all(
                isinstance(brief.get(k), list) and all(type(x) is str and x.strip() for x in brief[k])
                for k in ("subquestions", "queries")
            )
            or not 3 <= len(brief["subquestions"]) <= 6
            or not brief["queries"]
        ):
            raise ValueError("invalid_brief")
        s["brief"] = brief
        focus = str(brief.get("focus", goal))[:500]
        if req["corpus_mode"] != "provided":
            for query in brief["queries"][:2]:
                found, outcome = materials.discover(query[:600], meter, 4, dest / "online")
                add_docs(pool, found)
                action("search", brief["subquestions"][0], [], "寻找公开论文", outcome, query)
        scores = {d["id"]: 0.0 for d in pool}
        for query in [focus, *brief["queries"][:3]]:
            ranking = sorted(pool, key=lambda d: (-materials.paper_priority(d, query), d["id"]))
            for rank, d in enumerate(ranking, 1):
                scores[d["id"]] += 1 / (60 + rank)
        ordered = sorted(pool, key=lambda d: (-scores[d["id"]], d["id"]))
        if req["corpus_mode"] == "provided":
            action(
                "search",
                goal,
                [d["id"] for d in ordered],
                "给定文库内定位相关材料",
                len(ordered),
                " / ".join(brief["queries"][:3]),
            )
        for p in ordered:
            if (
                p["id"] in old.get("papers", {})
                and old["papers"][p["id"]]["sha256"] == hashlib.sha256(p["text"].encode()).hexdigest()
            ):
                read_one(p, focus)
        for p in [d for d in ordered if d["id"] not in s["papers"]][
            : min(4, req["budget"]["papers_to_read"])
        ]:
            read_one(p, focus)
        cards = lambda: _short_cards(s["papers"])
        if not any(c["facts"] for c in s["papers"].values()):
            raise ValueError("no_readable_evidence")
        gap = meter.call(
            "identify_gap",
            'Based on the cards, return {need_more:bool,gap:string,query:string,target_id:string,direction:"forward"|"backward",provisional:string}. Only ask for further reading when a specific unresolved issue could change the conclusion. Supply provisional answer before new evidence.',
            dict(**context, cards=cards()),
            480,
        )
        s["provisional"] = gap
        if gap.get("need_more") is True and meter.reads < meter.limit["papers_to_read"]:
            seed = next((d for d in ordered if d["id"] == gap.get("target_id")), ordered[0])
            related = materials.cited(seed, pool, gap.get("direction") == "forward")
            new = [p for p in related if p["id"] not in s["papers"]]
            action(
                "follow_citations",
                gap.get("gap"),
                [seed["id"]],
                "查找实际引用标识或题名",
                [d["id"] for d in related],
                "给定集合内的" + str(gap.get("direction")) + "引用；集合外的引文覆盖未知",
            )
            if (
                not new
                and req["corpus_mode"] != "provided"
                and meter.searches < meter.limit["search_requests"]
            ):
                traced, why = materials.online_citations(seed, gap.get("direction"), meter)
                add_docs(pool, traced)
                new = [d for d in pool if d["id"] in {p["id"] for p in traced} and d["id"] not in s["papers"]]
                action(
                    "follow_citations",
                    gap.get("gap"),
                    [seed["id"]],
                    "核对公开引文边",
                    [d["id"] for d in new],
                    why,
                )
            if (
                not new
                and req["corpus_mode"] != "provided"
                and meter.searches < meter.limit["search_requests"]
            ):
                found, outcome = materials.discover(
                    str(gap.get("query", focus))[:600], meter, 3, dest / "online"
                )
                add_docs(pool, found)
                new = [p for p in pool if p["id"] not in s["papers"]]
                action("search", gap.get("gap"), [], "补查缺失条件", outcome, str(gap.get("query")))
            candidates = new or [p for p in ordered if p["id"] not in s["papers"]]
            target = (
                max(candidates, key=lambda d: materials.paper_priority(d, str(gap["query"])))
                if candidates
                else seed
            )
            read_one(target, str(gap["gap"]) + " " + str(gap["query"]), target["id"] in s["papers"])
        facts = {c["id"] + "." + k for c in s["papers"].values() for k in c["facts"]}
        synthesis = meter.call(
            "compare_studies",
            "Answer the original question, including choice text verbatim when applicable. Return {answer:string,claims:[{text,sources:[fact keys]}],relations:[{left:paper id,right:paper id,relation,dimensions:[strings],reason,needed,sources:[fact keys from both papers]}],gaps:[{text,sources:[]}],changed_from_provisional:string,subquestion_status:[{question,known,missing}]}. For actual comparisons inspect denominator, split, reporting/threshold, training labels, compute budget and baselines. Relation enum comparable_agreement,comparable_conflict,different_conditions,insufficient_evidence. If key information absent use insufficient_evidence. Cite provided keys only. Answer in the language requested.",
            dict(
                **context,
                cards=cards(),
                provisional=gap.get("provisional"),
                subquestions=brief["subquestions"],
                prior_answer=old.get("findings", {}).get("answer"),
            ),
            2200,
        )

        def valid(rows):
            return [
                r
                for r in rows
                if isinstance(r.get("sources"), list)
                and r["sources"]
                and all(isinstance(k, str) and k in facts for k in r["sources"])
            ]

        for row in valid(_rows(synthesis, "relations")):
            left, right = row.get("left"), row.get("right")
            cited = {k.rpartition(".")[0] for k in row["sources"]}
            if left != right and {left, right} <= cited and row.get("relation") in RELATIONS:
                s["comparison"].append(row)
        claims = valid(_rows(synthesis, "claims"))
        s["findings"] = {
            "answer": str(synthesis.get("answer", "")) if claims else "证据不足，暂缓回答。",
            "claims": claims,
            "gaps": _rows(synthesis, "gaps"),
            "change": synthesis.get("changed_from_provisional"),
            "subquestions": synthesis.get("subquestion_status", []),
        }
        from ..harness.claims import assess_claims, needs_scope_check
        quotes = [dict(evidence=c["id"]+"."+key, evidence_id=fact["evidence_id"], quotation=fact["quote"],
                       access_level=c["access_level"], title=c["title"])
                  for c in s["papers"].values() for key,fact in c["facts"].items()]
        if needs_scope_check(goal + " " + s["findings"]["answer"], quotes):
            # Publish only reviewed statements if either the request or draft generalizes.
            draft_claims = claims
            claims = []
            s["findings"].update(claims=claims, answer="关键主张的适用范围尚待核验。")
            review = meter.call("review_claim_scope",
                "Independently check each drafted claim against the original quotations. Check dataset, method, "
                "comparator, metric, denominator, experimental conditions and direction. Return {claims:[{text,"
                "conditions,evidence_refs,support_status}]}. Cite the exact evidence key. State only what follows "
                "at the cited scope; label broader claims partial, contradicted or insufficient and explain why "
                "in conditions. Do not convert absence of evidence into contradiction. Write in the user's language.",
                dict(question=goal, drafts=draft_claims, quotations=quotes),1500)
            checks = assess_claims(review.get("claims"), quotes)
            save(dest/"claim_support.json",dict(revision=revision,claims=checks))
            claims = [dict(text=c["text"],sources=c["evidence_refs"]) for c in checks if c["support_status"]=="supported"]
            s["findings"]["claims"] = claims
            s["findings"]["answer"] = "\n\n".join(c["text"]+"（"+str(c["conditions"])+"）" for c in checks
                                                    if c["support_status"]=="supported") or "在当前证据下不能作出该比较结论。"
            s["findings"]["gaps"].extend(dict(text=f"{c['support_status']} · {c['conditions']}", sources=c["evidence_refs"])
                                          for c in checks if c["support_status"]!="supported")
        action(
            "compare_studies",
            goal,
            list(s["papers"]),
            "比较具体实验条件",
            len(s["comparison"]),
            str(s["findings"]["change"]),
        )
        if (
            brief.get("wants_design")
            or req["mode"] == "research_and_pilot"
            or selected
            or re.search(
                r"设计.*实验|判别实验|design.{0,60}experiment|propose.{0,60}hypothes", instruction, re.I
            )
        ):
            initial = meter.call(
                "hypotheses",
                "Return {candidates:[objects]}. When supported generate 4–6 mechanistically distinct alternatives, fewer when evidence is thin. Each has id H1 etc, gap_id,intervention,mechanism,nearest_work,difference,rival,prediction,falsifier,test,resources,cost,sources:[valid fact keys]. For retrieval pilot include explicit prediction about reranking within fixed multi-query candidates. Use Chinese for Chinese goals.",
                dict(
                    **context,
                    cards=cards(),
                    gaps=s["findings"]["gaps"],
                    prior=old.get("hypotheses", {}).get("retained", []),
                ),
                2300,
            )
            candidates = valid(_rows(initial, "candidates"))
            needed = set(
                "id gap_id intervention mechanism nearest_work difference rival prediction falsifier test resources cost sources".split()
            )
            candidates = [c for c in candidates if needed <= c.keys()]
            if not candidates:
                raise ValueError("no_grounded_candidate")
            critic = meter.call(
                "critique",
                "Check each candidate against the nearest actual paper and resource constraints. Return {retained:[complete revised candidate objects with same fields and original IDs, including rank_reason],decisions:[{id,action,reason,change}],missing:string}. Keep 2–3 or fewer if evidence insufficient. Make concrete changes to confounded controls, falsifiers, duplication. Preserve selected candidate if defensible; explicitly explain rejection otherwise.",
                dict(**context, candidates=candidates, cards=cards()),
                2100,
            )
            retained = [
                r
                for r in valid(_rows(critic, "retained"))
                if needed <= r.keys() and r["id"] in {c["id"] for c in candidates}
            ][:3]
            s["hypotheses"] = dict(
                initial=candidates,
                retained=retained,
                critique=_rows(critic, "decisions"),
                missing=critic.get("missing"),
            )
            action(
                "critique_findings",
                goal,
                [c["id"] for c in candidates],
                "检查近邻、竞争解释和控制",
                critic.get("decisions", []),
                "按材料和预算修订候选",
            )
            if not retained:
                raise ValueError("no_retained_hypothesis")
            if selected:
                chosen = copy.deepcopy(next(x for x in old["hypotheses"]["retained"] if x["id"] == selected))
                if not all(k in facts for k in chosen["sources"]):
                    raise ValueError("selected_hypothesis_needs_updated_evidence")
                s["hypotheses"]["selected_from_revision"] = old["revision"]
                retained[:] = [chosen] + [h for h in retained if h["id"] != selected][:2]
            else:
                chosen = retained[0]
            action(
                "propose_or_revise_hypothesis",
                goal,
                [x["id"] for x in retained],
                "保留可区分的干预",
                chosen["id"],
                chosen.get("rank_reason", chosen["test"]),
            )
            protocol = design_protocol(req, chosen, brief.get("pilot_relevant") is True, context, meter, s["papers"])
            ready = protocol["execution_readiness"]
            s["protocol"] = protocol
            action(
                "design_experiment",
                goal,
                [chosen["id"]],
                "编译受支持的实验协议",
                ready,
                str(protocol["missing"]),
            )
            if ready == "ready" and req["mode"] == "research_and_pilot":
                s["pilot"] = pilot.run(
                    req["pilot_dataset"], dest / "pilot", reg, meter, req["budget"]["pilot_queries"], **({"adaptive": True} if req.get("harness",{}).get("adaptive_rerank") else {}), **({"retrieval_policy":req["harness"]["retrieval_policy"]} if req.get("harness",{}).get("retrieval_policy") else {})
                )
                chosen["pilot_update"] = s["pilot"]["update"]
                if chosen["pilot_update"]["priority"] == "lower":
                    retained.remove(chosen)
                    retained.append(chosen)
                s["findings"]["pilot_conclusion"] = s["pilot"]["update"]["statement"]
                action(
                    "run_pilot",
                    protocol["research_question"],
                    [chosen["id"]],
                    "比较固定查询上的检索效果",
                    s["pilot"]["metrics_ref"],
                    s["pilot"]["update"]["statement"],
                )
        s["status"] = "completed" if claims else "needs_evidence"
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as e:
        s["status"] = "partial"
        s["errors"].append(
            type(e).__name__ + " at " + (meter.calls[-1]["role"] if meter.calls else "preflight")
        )
        if isinstance(e, BudgetError):
            s["errors"].append("budget_limit")
        elif getattr(e, "code", None):
            s["errors"].append(e.code)
        elif str(e) in {
            "no_readable_evidence",
            "no_grounded_candidate",
            "no_retained_hypothesis",
            "incomplete_protocol",
        }:
            s["errors"].append(str(e))
        if not s["findings"] and not any(c["facts"] for c in s["papers"].values()):
            s["findings"] = {
                "answer": "当前资料没有可定位的研究事实。",
                "claims": [],
                "gaps": [
                    {
                        "text": "请补充与问题直接相关、可提取正文的论文或方法章节，再核对划分、指标与预算。",
                        "sources": [],
                    }
                ],
            }
    action(
        "write_report", goal, list(s["papers"]), "输出当前证据与限制", s["status"], "根据同一结构化状态生成"
    )
    action(
        "stop",
        goal,
        [],
        "评估继续工作的价值",
        s["errors"] or s["findings"].get("gaps", []),
        "已完成本轮或达到边界",
    )
    project(s)
    s["usage"] = meter.summary()
    s["report"] = str(dest / "research_report.md")
    s["changes"] = dict(
        instruction=instruction,
        old_answer=old.get("findings", {}).get("answer"),
        new_answer=s["findings"].get("answer"),
        reused=s["reused"],
        read=s["new_readings"],
    )
    priorfacts = {pid + "." + k: v for pid, c in old.get("papers", {}).items() for k, v in c["facts"].items()}
    newfacts = {pid + "." + k: v for pid, c in s["papers"].items() for k, v in c["facts"].items()}
    s["changes"].update(
        added_facts=sorted(newfacts.keys() - priorfacts.keys()),
        revised_facts=sorted(k for k in newfacts.keys() & priorfacts.keys() if newfacts[k] != priorfacts[k]),
        preserved_facts=sorted(
            k for k in newfacts.keys() & priorfacts.keys() if newfacts[k] == priorfacts[k]
        ),
    )
    return _publish(s, folder, dest, reg, pool)


def _publish(s, folder, dest, reg, pool):
    revision = s["revision"]
    s["workflow_status"] = "report_written"
    s.setdefault("execution_status","failed" if s.get("errors") and not s.get("findings") else "completed")
    s.setdefault("goal_status","partial" if s.get("findings",{}).get("gaps") else "unknown")
    s["result_schema_version"]=2
    if s.get("method_review"):
        save(dest / "method-comparison.json", s["method_review"])
    save(dest / "corpus.json", pool)
    save(dest / "request.json", s["request"])
    for name, obj in (
        ("papers", s["papers"]),
        ("findings", s["findings"]),
        ("hypotheses", s["hypotheses"]),
        ("experiment_protocol", s["protocol"]),
    ):
        save(dest / (name + ".json"), obj)
    write_tables(s, dest)
    with (dest / "relations.csv").open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["left", "right", "relation", "dimensions", "reason", "needed", "sources"])
        for row in s["comparison"]:
            writer.writerow(
                [
                    row.get(k)
                    for k in ("left", "right", "relation", "dimensions", "reason", "needed", "sources")
                ]
            )
    quotes = []
    anchors = set()
    for c in s["papers"].values():
        for v in c["facts"].values():
            if v["evidence_id"] in anchors:
                continue
            anchors.add(v["evidence_id"])
            quotes.extend(
                [
                    '<a id="e-' + v["evidence_id"] + '"></a>',
                    c["title"] + " · " + str(v["start"]) + "–" + str(v["end"]),
                    *["    " + line for line in v["quote"].splitlines()],
                    "",
                ]
            )
    (dest / "evidence.md").write_text("\n\n".join(quotes), encoding="utf-8")
    s["has_claim_audit"] = (dest / "claim_support.json").is_file()
    (dest / "research_report.md").write_text(_render(s), encoding="utf-8")
    inputs = sorted({f["artifact_ref"] for c in s["papers"].values() for f in c["facts"].values()})
    artifacts = {}
    for file, upstream in (
        ("request.json", []),
        ("papers.json", inputs),
        *([("method-comparison.json", ["papers.json"])] if s.get("method_review") else []),
        ("comparison.json", ["papers.json"]),
        ("comparison.csv", ["comparison.json"]),
        ("relations.csv", ["comparison.json"]),
        *(([("claim_support.json", ["papers.json"])]) if s["has_claim_audit"] else []),
        ("findings.json", ["comparison.json", "papers.json"] + (["claim_support.json"] if s["has_claim_audit"] else [])),
        ("hypotheses.json", ["findings.json"]),
        ("experiment_protocol.json", ["hypotheses.json"]),
        (
            "research_report.md",
            ["findings.json", "comparison.json", "hypotheses.json", "experiment_protocol.json"],
        ),
    ):
        deps = [artifacts.get(k, k) for k in upstream]
        imported = s.get("study", {}).get("artifacts", {}).get(file)
        if imported:
            deps.append(imported["parent_ref"])
        if file in {"findings.json","research_report.md"} and "method-comparison.json" in artifacts:
            deps.append(artifacts["method-comparison.json"])
        if file == "hypotheses.json":
            deps.extend(item["metrics_ref"] for item in s.get("study_feedback", []))
        if file == "experiment_protocol.json" and s.get("selected_protocol_ref"):
            deps.append(s["selected_protocol_ref"])

        if file == "research_report.md" and s.get("harness"):
            deps.extend(r["ref"] for r in s["harness"]["actions"] if r.get("ref"))
        if file == "research_report.md" and s.get("pilot"):
            deps.extend(s["pilot"][k] for k in ("metrics_ref", "figure_ref") if s["pilot"].get(k))
        artifacts[file] = reg.register(dest / file, "analyst-" + file.replace(".", "-"), deps=list(dict.fromkeys(deps)))["record"][
            "ref"
        ]
    s["artifacts"] = artifacts
    save(
        dest / "session.json",
        {
            k: s[k]
            for k in (
                "session_id",
                "revision",
                "parent",
                "brief",
                "actions",
                "changes",
                "usage",
                "artifacts",
                "status",
            )
        },
    )
    s["session_ref"] = reg.register(dest / "session.json", "analyst-session", deps=list(artifacts.values()))[
        "record"
    ]["ref"]
    save(dest / "research_summary.json", s)
    save(folder / "latest.json", {"revision": revision})
    return s


def start_research(value, root, *, progress=None, meter=None, session_id=None):
    return _execute(
        request(configured(value, root)), root, session_id or uuid.uuid4().hex, progress=progress, meter=meter
    )


def continue_research(
    root,
    sid,
    instruction,
    new_materials=(),
    *,
    budget=None,
    scope=None,
    selected=None,
    mode=None,
    progress=None,
    meter=None,
    conversation_state=None,
    request_overrides=None,
):
    folder = _root(root, sid)
    if not (folder / "latest.json").is_file():
        raise ValueError("Unknown research session")
    with closing(sqlite3.connect(folder / "revision-lock.sqlite", timeout=0.2)) as db:
        db.execute("BEGIN IMMEDIATE")
        old = get_research(root, sid)
        (folder/"pause.request").unlink(missing_ok=True)
        req = copy.deepcopy(old["request"])
        req["materials"] = list(dict.fromkeys([*req["materials"], *new_materials]))
        from ..harness.study import resolve_selection
        selected = resolve_selection(old, instruction, selected)
        if budget:
            req["budget"] = {**req["budget"], **budget}
        if scope:
            req["scope"] = {**req["scope"], **scope}
        req["mode"] = mode or ("harness" if req["mode"] == "harness" else "research")
        if instruction:
            req["constraints"]["followup"] = instruction
        if conversation_state is not None:req["conversation_state"]=conversation_state
        if request_overrides:
            for field in ("model_profile","corpus_mode","harness","scope","budget"):
                if field in request_overrides:req[field]=request_overrides[field]
        return _execute(request(req), root, sid, old, instruction, selected, progress, meter)


def export_research(root, sid, revision=None):
    import io, zipfile

    state = get_research(root, sid)
    if revision is not None:
        if not re.fullmatch("rev-[0-9a-f]{12}",revision):raise ValueError("Invalid revision")
        state=load(_root(root,sid)/revision/"research_summary.json")
    folder = Path(state["report"]).parent
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in (
            "research_report.md",
            "research_summary.json",
            "papers.json",
            "comparison.json",
            "comparison.csv",
            "findings.json",
            "hypotheses.json",
            "experiment_protocol.json",
            "evidence.md",
            "request.json",
            "progress.json",
        ):
            archive.write(folder / name, name)
        if (folder / "session.json").exists():
            archive.write(folder / "session.json", "session.json")
        if (folder / "method-comparison.json").is_file():
            archive.write(folder / "method-comparison.json", "method-comparison.json")
        if (folder / "relations.csv").exists():
            archive.write(folder / "relations.csv", "relations.csv")
        if state.get("harness"):
            for path in sorted((folder/"experiment").rglob("*")):
                if path.is_file() and path.resolve().is_relative_to(folder) and "pi-agent" not in path.relative_to(folder).parts and path.name not in {"pi.stderr.log","task-lock.sqlite","task-lock.sqlite-journal"}:
                    archive.write(path,path.relative_to(folder).as_posix())
        if state["pilot"]:
            for name in ("protocol.json", "paired.csv", "metrics.json", "receipt.json", "rankings.json"):
                archive.write(folder / "pilot" / name, "pilot/" + name)
            if state["pilot"].get("figure"):
                image = Path(state["pilot"]["figure"]).resolve()
                if not image.is_relative_to(_root(root, sid)):
                    raise ValueError("Unexpected figure path")
                archive.write(image, "pilot/retrieval.png")
            if (folder / "pilot/costs.csv").exists():
                archive.write(folder / "pilot/costs.csv", "pilot/costs.csv")
    return stream.getvalue()
