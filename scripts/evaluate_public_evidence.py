"""Run the public, model-free LongMemEval-S and LitQA2 evidence controls on the normal product paths."""

import argparse
import hashlib
import json
import random
import statistics
import sys
import tempfile
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reproproof.agent import run_agent
from reproproof.chat_store import ChatStore
from reproproof.conversation_store import Memory
from reproproof.history_answer import answer as read_history
from scripts.evaluate_benchmark_repairs import history_question, import_history


class RereadProbe:
    """Ask for the existing bounded reread without choosing or generating an answer."""

    def __init__(self):
        self.rounds = []

    def available_calls(self):
        # This probe measures one five-message read and one bounded follow-up.
        return 2 - len(self.rounds)

    def call(self, role, instruction, context, limit):
        if not self.available_calls() or role not in {"turn.explain_history", "turn.explain_history.followup"}:
            raise ValueError("Unexpected operation in the fixed two-read control")
        self.rounds.append({p["message_id"] for p in context["passages"]})
        return {"stance": "abstained", "gap": "Measure bounded reread coverage"}


def memory_case(question, temp):
    sessions = []
    for sid, date, turns in zip(question["haystack_session_ids"], question["haystack_dates"],
                                question["haystack_sessions"], strict=True):
        sessions.append({"id": sid, "date": date, "turns": [
            {"role": t["role"], "content": t["content"]} for t in turns
        ]})
    case = {"id": question["question_id"], "question": question["question"],
            "question_date": question["question_date"], "sessions": sessions}
    store = ChatStore(temp / "cold.sqlite")
    mem = Memory(store)
    chat, ids = import_history(mem, store, case)
    prompt = history_question(case)
    turn, _ = mem.begin(chat, uuid.uuid4().hex, prompt, {"q": prompt})
    pack = mem.context(chat, turn["user_id"], prompt, capacity=60500)
    selected = [s["message_id"] for s in pack["recall"][:7] if s["message_id"] in ids]
    reader = RereadProbe()
    read_history(mem, chat, pack, selected[:5], reader, turn["user_id"])

    # Match turn labels only after retrieval, using the observed IDs in insertion order.
    annotated = [t for session in question["haystack_sessions"] for t in session]
    support = {mid for mid, turn in zip(ids, annotated, strict=True) if turn.get("has_answer")}
    expected = set(question["answer_session_ids"])
    is_absent = case["id"].endswith("_abs")
    if not is_absent and (not support or not expected):
        raise ValueError("Answerable case lacks session or turn relevance labels")
    rounds = reader.rounds or [set()]
    sessions_seen = {ids[mid] for mid in selected}
    return {
        "id": case["id"], "absent": is_absent, "returned": len(selected),
        "session_recall7": None if is_absent else len(sessions_seen & expected) / len(expected),
        "hit7": None if is_absent else bool(set(selected) & support),
        "initial_hit": None if is_absent else bool(rounds[0] & support),
        "reread_hit": None if is_absent else bool(rounds[-1] & support),
        "reread_complete": None if is_absent else support <= rounds[-1],
    }


def literature_case(example, temp):
    key = example["id"]
    choices = [example["ideal"], *example["distractors"], "Insufficient information to answer the question"]
    random.Random("ReproProof-public-confirmation/" + key).shuffle(choices)
    options = {chr(65 + i): text for i, text in enumerate(choices)}
    prompt = example["question"] + "\n" + "\n".join(f"({key}) {text}" for key, text in options.items())
    files = []
    if example["key-passage"]:
        passage = temp / "primary-passage.txt"
        passage.write_text(example["key-passage"], encoding="utf-8")
        files.append(passage)
    result = run_agent(prompt, temp / "work", provider="offline", intent_provider="offline",
                       embedding="lexical", network=False, source_scope="selected", sources=files, max_rounds=1)
    decision = result.get("decision") or {}
    correct = decision.get("stance") == "answered" and options.get(decision.get("choice")) == example["ideal"]
    return {"id": key, "supplied": bool(files), "passage_read": result["retrieved_chunks"] > 0,
            "stance": decision.get("stance"), "correct": correct}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["memory", "litqa"])
    parser.add_argument("--input", type=Path, required=True, help="Official LongMemEval-S JSON or pinned LitQA2 Parquet")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.suite == "memory":
        examples = json.loads(args.input.read_bytes())
        run_case = memory_case
    else:
        import pyarrow.parquet as parquet  # Only required to read LAB-Bench's public release format.
        examples = parquet.read_table(args.input, columns=["id", "question", "ideal", "distractors", "key-passage"]).to_pylist()
        run_case = literature_case
    rows = []
    for example in examples:
        with tempfile.TemporaryDirectory() as work:
            rows.append(run_case(example, Path(work)))
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate question identifier")
    if args.suite == "memory":
        scored = [r for r in rows if not r["absent"]]
        summary = {"answerable": len(scored), "session_recall7": statistics.mean(r["session_recall7"] for r in scored),
                   **{k: sum(r[k] for r in scored) for k in ("hit7", "initial_hit", "reread_hit", "reread_complete")}}
    else:
        summary = {**{k: sum(r[k] for r in rows) for k in ("supplied", "passage_read", "correct")},
                   "stances": dict(Counter(r["stance"] for r in rows))}
    fingerprint = hashlib.sha256()
    with args.input.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            fingerprint.update(block)
    digest = fingerprint.hexdigest()
    report = {"case_count": len(rows), "input_sha256": digest, "live_model_calls": 0, "summary": summary, "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=2))


if __name__ == "__main__":
    main()
