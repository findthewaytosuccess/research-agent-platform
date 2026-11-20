"""Transfer a published child revision into its parent's evidence registry."""

import copy
import hashlib
import json
import re

from ..analyst.model import save
from ..research_runtime import evidence
from ..research_runtime.store import Registry

OBJECTS = {
    "papers": "papers.json",
    "findings": "findings.json",
    "comparison": "comparison.json",
    "hypotheses": "hypotheses.json",
    "protocol": "experiment_protocol.json",
    "table": "comparison.csv",
    "relations": "relations.csv",
    "report": "research_report.md",
}


def stage(state):
    """Isolate changes until the parent accepts the tool observation."""
    return {
        **state,
        "papers": dict(state["papers"]),
        "new_readings": list(state["new_readings"]),
        "hypotheses": copy.deepcopy(state["hypotheses"]),
        "protocol": copy.deepcopy(state["protocol"]),
        "study_feedback": list(state.get("study_feedback", [])),
    }


def receive(child, root, parent, state):
    """Import verified bytes, then install the new active study only after validating all spans."""
    sid, revision = child["session_id"], child["revision"]
    source = Registry(root / "deep-research" / sid / "registry", "analyst-" + sid)
    with source.db() as src, parent.db(True) as dst:
        session = source.read(src, child["session_ref"])
        published = json.loads(session)
        if (published["session_id"], published["revision"]) != (sid, revision):
            raise ValueError("Child publication does not match the requested study")
        origin = parent.put(dst, "child-session-" + sid, session, "session.json")["record"]["ref"]
        links = {}

        def mirror(ref, name):
            data = source.read(src, ref)
            imported = parent.put(dst, "child-" + ref.replace("@", "-"), data, name, deps=[origin])[
                "record"
            ]
            links[name] = dict(child_ref=ref, parent_ref=imported["ref"], sha256=imported["sha256"])
            return data, imported["ref"]

        contents = {}
        for key, name in OBJECTS.items():
            contents[key], _ = mirror(published["artifacts"][name], name)
        cards = json.loads(contents["papers"])
        for card in cards.values():
            for fact in card["facts"].values():
                ref = fact["artifact_ref"]
                name = "source-" + ref + ".txt"
                if name not in links:
                    mirror(ref, name)
                local = links[name]["parent_ref"]
                selector = dict(type="text_span", char_start=fact["start"], char_end=fact["end"])
                child_span = evidence.show(src, fact["evidence_id"])
                if (
                    child_span["artifact_ref"] != ref
                    or child_span["selector"] != selector
                    or child_span["source_sha256"] != card["sha256"]
                ):
                    raise ValueError("Child evidence does not identify the published paper span")
                span = evidence.register(parent, dst, local, selector)["evidence"]
                if span["selected_value"] != fact["quote"]:
                    raise ValueError("Child quotation differs from its registered source")
                fact.update(
                    child_evidence_id=fact["evidence_id"],
                    child_artifact_ref=ref,
                    evidence_id=span["evidence_id"],
                    artifact_ref=local,
                )
        hypotheses = json.loads(contents["hypotheses"])
        ids = [h["id"] for h in hypotheses.get("retained", [])]
        if len(set(ids)) != len(ids):
            raise ValueError("Child retained hypothesis IDs are ambiguous")
        for h in hypotheses.get("retained", []):
            h["study_key"] = f"{sid}/{revision}/{h['id']}"
        protocol = json.loads(contents["protocol"])
        if protocol and protocol.get("hypothesis_id") not in ids:
            raise ValueError("Child protocol is not bound to a retained hypothesis")
    findings = json.loads(contents["findings"])
    contract = dict(
        schema_version=1,
        session_id=sid,
        revision=revision,
        status=child["status"],
        state_version=(child["request"].get("conversation_state") or {}).get("state_version"),
        child_session_ref=child["session_ref"],
        origin_ref=origin,
        artifacts=links,
        pilot_relevant=child["brief"].get("pilot_relevant") is True,
        retained=[h["study_key"] for h in hypotheses.get("retained", [])],
        answer=findings.get("answer", ""),
        gaps=findings.get("gaps", []),
        claims=findings.get("claims", []),
    )
    state["papers"].update(cards)
    state["selected_protocol_ref"] = None
    state.update(
        study=contract,
        hypotheses=hypotheses,
        protocol=protocol,
        pilot=None,
        comparison=json.loads(contents["comparison"])["relations"],
        study_feedback=[],
    )
    state["new_readings"].extend(pid for pid in cards if pid not in state["new_readings"])
    return contract


def restore(previous, state, pool):
    study = previous.get("study")
    if not study:
        return
    old, new = previous["request"], state["request"]
    if any(old.get(k) != new.get(k) for k in ("materials", "corpus_ref", "scope", "corpus_mode")):
        return
    for paper in pool:
        card = previous["papers"].get(paper["id"])
        if card and hashlib.sha256(paper["text"].encode()).hexdigest() != card["sha256"]:
            return
    for key in (
        "study",
        "hypotheses",
        "protocol",
        "comparison",
        "study_feedback",
        "selected_protocol_ref",
    ):
        if key in previous:
            state[key] = copy.deepcopy(previous[key])
    state["papers"].update(copy.deepcopy(previous["papers"]))

    def conditions(req):
        return (
            {k: v for k, v in req["constraints"].items() if k != "followup"},
            (req.get("conversation_state") or {}).get("items", []),
            req.get("pilot_dataset"),
        )

    if state["protocol"] and conditions(old) != conditions(new):
        state["protocol"]["execution_readiness"] = "requires_review"
        state["protocol"].pop("executed_subtest", None)
        state.pop("selected_protocol_ref", None)
        for hypothesis in state["hypotheses"].get("retained", []):
            hypothesis.pop("pilot_update", None)


def ordinal_selection(instruction):
    match = re.fullmatch(
        r"\s*(?:请)?(?:继续)?(?:选择|检验|验证|测试)第\s*([1-9]\d*|[一二三])\s*个(?:保留的?)?假设[。！!\s]*",
        instruction or "",
    )
    if match:
        return int(match[1]) if match[1].isdigit() else "一二三".index(match[1]) + 1
    return None


def resolve_selection(previous, instruction, selected):
    retained = previous.get("hypotheses", {}).get("retained", [])
    if not selected:
        n = ordinal_selection(instruction)
        if n is None:
            return None
        if n > len(retained):
            raise ValueError("Requested retained hypothesis does not exist in this revision")
        return retained[n - 1]["id"]
    for h in retained:
        if selected in (h["id"], h.get("study_key")):
            return h["id"]
    raise ValueError("Unknown retained hypothesis in the pinned revision")


def select(state, hypothesis_id, meter, registry, attempt):
    from ..analyst.service import design_protocol

    handoff = state.get("study")
    if not handoff or handoff["status"] != "completed":
        raise ValueError("An applicable completed literature study is required")
    hypotheses = state["hypotheses"]
    chosen = next(
        (h for h in hypotheses["retained"] if hypothesis_id in (h["id"], h["study_key"])), None
    )
    if not chosen:
        raise ValueError("Hypothesis does not belong to this study revision")
    req = state["request"]
    protocol = state["protocol"]
    if (
        protocol.get("hypothesis_id") != chosen["id"]
        or protocol.get("execution_readiness") == "requires_review"
    ):
        protocol = design_protocol(
            req,
            chosen,
            handoff["pilot_relevant"],
            {
                "question": req["question"],
                "scope": req["scope"],
                "constraints": req["constraints"],
                "active_conditions": (req.get("conversation_state") or {}).get("items", []),
            },
            meter,
            state["papers"],
        )
    if state.get("pilot") and state.get("study_feedback"):
        if state["study_feedback"][-1]["study_key"] != chosen["study_key"]:
            state["pilot"] = None
    protocol = {**protocol, "study_key": chosen["study_key"]}
    save(attempt / "selected-protocol.json", protocol)
    dependencies = [
        handoff["artifacts"][n]["parent_ref"] for n in ("hypotheses.json", "experiment_protocol.json")
    ]
    ref = registry.register(
        attempt / "selected-protocol.json", "selected-study-protocol", deps=dependencies
    )["record"]["ref"]
    state.update(protocol=protocol, selected_protocol_ref=ref)
    hypotheses["selected"] = chosen["id"]
    return dict(hypothesis=chosen, protocol=protocol, parent_ref=ref)


def read_object(state, args, registry):
    handoff = state.get("study")
    if not handoff:
        raise ValueError("No pinned literature study")
    category = args["object"]
    ident = args.get("id")
    if category == "protocol" and state.get("selected_protocol_ref"):
        chosen = state["protocol"]
        if ident is not None and ident not in (chosen["hypothesis_id"], chosen["study_key"]):
            raise ValueError("Selected protocol belongs to a different hypothesis")
        ref = state["selected_protocol_ref"]
        with registry.db() as db:
            value = json.loads(registry.read(db, ref))
        return dict(study_key=chosen["study_key"], parent_ref=ref, value=value), [ref]
    if category == "protocol" and state["protocol"].get("execution_readiness") == "requires_review":
        raise ValueError("Conditions changed; reselect the hypothesis to review the protocol")
    if category == "feedback":
        events = [
            event
            for event in state.get("study_feedback", [])
            if ident is None or event["study_key"] == ident
        ]
        with registry.db() as db:
            values = [
                {**event, "macro": json.loads(registry.read(db, event["metrics_ref"]))["macro"]}
                for event in events
            ]
        return dict(value=values, revision=handoff["revision"]), [e["metrics_ref"] for e in events]
    name = OBJECTS[category]
    binding = handoff["artifacts"][name]
    with registry.db() as db:
        raw = registry.read(db, binding["parent_ref"])
    value = json.loads(raw) if name.endswith(".json") else raw.decode("utf-8-sig")
    if ident is not None:
        if category == "hypotheses":
            value = next(
                (
                    h
                    for h in value["retained"]
                    if ident in (h["id"], f"{handoff['session_id']}/{handoff['revision']}/{h['id']}")
                ),
                None,
            )
        elif category == "papers":
            value = value.get(ident)
        else:
            raise ValueError("ID selection requires papers or hypotheses")
        if value is None:
            raise ValueError("Unknown object ID in this revision")
    return dict(session=handoff["session_id"], revision=handoff["revision"], **binding, value=value), [
        binding["parent_ref"]
    ]


def context(state):
    study = state.get("study")
    if study:
        return dict(
            session=study["session_id"],
            revision=study["revision"],
            state_version=study["state_version"],
            objects=[*OBJECTS, "feedback"],
            hypotheses=[
                dict(id=h["id"], key=h["study_key"], prediction=h["prediction"])
                for h in state["hypotheses"].get("retained", [])
            ],
            selected=state["hypotheses"].get("selected"),
            readiness=state["protocol"].get("execution_readiness"),
            feedback=state.get("study_feedback", [])[-2:],
        )
