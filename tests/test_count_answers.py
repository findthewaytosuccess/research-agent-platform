import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient

from reproproof.analyst.model import Meter
from reproproof.api import create_app
from reproproof.synthesis import synthesize


QUESTION = "AtlasBench 包含多少个评测问题？请给出证据。"
QUOTE = "With 731 carefully curated questions, AtlasBench reports a 30% decline in accuracy."
INTRO = "AtlasBench evaluates interactive memory over long conversations. " * 5


def hit(text, **extra):
    return dict({"text": text, "title": "AtlasBench", "chunk_id": "p1-3",
                 "document_id": "p1", "access_level": "abstract", "char_start": 0}, **extra)


class CountAnswerTests(unittest.TestCase):
    def test_answer_quotes_the_matching_sentence_beyond_the_preview(self):
        for count in ("731", "108"):
            quote = QUOTE.replace("731", count)
            result = synthesize(QUESTION, [hit(INTRO + quote)])
            self.assertEqual(result["claims"][0]["evidence"], [{"chunk_id": "p1-3", "quote": quote}])
            self.assertTrue(result["answer"].startswith(f"问题数量为 {count}。"))
            self.assertIn(quote, result["answer"])

    def test_count_must_bind_the_quantity_to_the_right_object_and_scope(self):
        samples = [
            hit("AtlasBench reports a 30% reduction in error in 2024."),
            hit("AtlasBench includes 18 participants who answered questions."),
            hit("OtherBench contains 33 questions and is compared with AtlasBench."),
            hit("AtlasBench missed 12 questions during its most recent evaluation."),
            hit("AtlasBench's training split contains 75 questions."),
            hit("AtlasBench does not contain 45 questions."),
            hit("AtlasBench contains between 31 and 45 questions."),
            hit("AtlasBench contains 10–25 questions."),
            hit("AtlasBench contains 55 questions.", access_level="metadata"),
            hit("AtlasBench contains 12 questions.", char_start=135),
            hit(QUOTE + " AtlasBench also contains 64 questions."),
        ]
        for row in samples:
            with self.subTest(text=row["text"], access=row["access_level"]):
                result = synthesize(QUESTION, [row])
                self.assertEqual(result["claims"], [])
                self.assertTrue(result["gaps"])
        self.assertEqual(synthesize(QUESTION, [hit(QUOTE), hit("AtlasBench contains 63 questions.")])["claims"], [])

    def test_live_review_can_resolve_other_wording_only_with_the_exact_source_and_number(self):
        quote = "AtlasBench was constructed from 64 questions."
        def reviewer(source, literal, value):
            return lambda _: {"count_evidence": {"source": source, "quote": literal, "value": value}}

        self.assertFalse(synthesize(QUESTION, [hit(quote)])["claims"])
        accepted = synthesize(QUESTION, [hit(quote)], respond=reviewer("p1-3", quote, "64"))
        self.assertIn("64", accepted["answer"].splitlines()[0])
        for source, literal, value in (("p2", quote, "64"), ("p1-3", quote, "99"), ("p1-3", "64 questions", "64")):
            with self.subTest(source=source, literal=literal, value=value):
                self.assertFalse(synthesize(QUESTION, [hit(quote)], respond=reviewer(source, literal, value))["claims"])

    def test_subjects_and_units_are_not_tied_to_one_benchmark(self):
        cases = [
            ("How many participants did the study include?", "This study recruited 1,204 participants.", "1204"),
            ("云图研究包含多少个样本？", "云图研究共计45个样本。", "45"),
            ("How many sensors does ArrayLab contain?", "ArrayLab contains 72 sensors.", "72"),
        ]
        for question, quote, value in cases:
            with self.subTest(question=question):
                result = synthesize(question, [hit(quote)])
                self.assertIn(value, result["answer"].splitlines()[0])
                self.assertEqual(result["claims"][0]["evidence"][0]["quote"], quote)
        unfinished = synthesize(QUESTION + "还要解释为什么准确率发生变化。", [hit(QUOTE)])
        self.assertFalse(unfinished["claims"])

    def test_source_replacement_and_measurement_units_do_not_supply_a_count(self):
        import hashlib
        from reproproof.count_answer import count_question
        from reproproof.harness.reading import registered_passages
        from reproproof.paper_quantities import scalar_check

        self.assertIsNone(count_question("How many milliseconds did the delay take?"))
        raw = "The delay was 0.25 seconds."
        check = scalar_check("How many milliseconds did the delay take?", "250",
                             [dict(source="p", start=0, end=len(raw), quote=raw)])
        self.assertEqual(check["status"], "direct")

        quote = "AtlasBench contains 31 questions."
        cards = {"p":dict(title="AtlasBench", access_level="abstract", sha256=hashlib.sha256(quote.encode()).hexdigest(),
                          facts={"f":dict(start=0, end=len(quote), quote=quote, evidence_id="e1")})}
        self.assertEqual(len(list(registered_passages(cards, [dict(id="p", text=quote)]))), 1)
        self.assertFalse(list(registered_passages(cards, [dict(id="p", text=quote + " A later update supersedes this value.")])))

    def test_normal_chat_and_frozen_research_agree_on_answer_and_status(self):
        with tempfile.TemporaryDirectory() as temp:
            app = create_app(out=Path(temp), auth_required=False)
            with TestClient(app, base_url="http://localhost:8765", headers={"Origin": "http://localhost:8765"}) as client:
                missing = "AtlasBench reports 30% lower accuracy in 2024."
                for route, provider, quote, expected in (
                    ("turn", "offline", QUOTE, "completed"), ("turn", "offline", missing, "needs_evidence"),
                    ("turn", "deepseek", QUOTE, "completed"), ("turn", "deepseek", missing, "needs_evidence"),
                    ("study", "deepseek", QUOTE, "completed"), ("study", "deepseek", missing, "needs_evidence"),
                ):
                    with self.subTest(route=route, provider=provider, expected=expected):
                        chat = client.post("/api/chats", json={}).json()["id"]
                        lib = app.state.workbench.library
                        doc = lib.ingest([dict(title="AtlasBench " + uuid.uuid4().hex, abstract=quote,
                                               url="https://example.org/" + uuid.uuid4().hex, provider="crossref",
                                               access_level="abstract", public=True)])["paper_ids"][0]
                        # Deliberately claim success even when the selected paper has only a percentage.
                        def model(meter, role, task, ctx, *args):
                            if role.endswith("locate_evidence"):
                                fragment = "731 carefully curated questions" if expected == "completed" else quote
                                return {"facts": [{"answer": "999 questions", "quote": fragment, "excerpt": 0}]}
                            if role == "verify_conclusion":
                                return {"complete": True, "answer": "999 questions"}
                            raise AssertionError(role)

                        with patch.object(Meter, "_once", model):
                            if route == "study":
                                resp = client.post("/api/conversation-study", json=dict(
                                    chat_id=chat, request_id=uuid.uuid4().hex, request=dict(
                                        question=QUESTION, mode="harness", model_profile=provider,
                                        corpus_mode="provided", materials=["library:"+doc])))
                                self.assertEqual(resp.status_code, 202, resp.text)
                                jid = resp.json()["id"]
                            else:
                                resp = client.post("/api/turns", json=dict(
                                    chat_id=chat, request_id=uuid.uuid4().hex, mode="agent", provider=provider,
                                    question=QUESTION, paper_refs=["library:" + doc], source_scope="selected",
                                    sources=[], cases=[], max_actions=8, max_experiments=0, network=False,
                                    embedding="lexical", intent_provider="offline"))
                                self.assertEqual(resp.status_code, 200, resp.text)
                                jid = resp.json()["job_id"]
                            deadline = time.monotonic() + 15
                            while time.monotonic() < deadline:
                                job = client.get("/api/jobs/" + jid).json()
                                if job.get("status") in {"completed", "failed", "cancelled"}:
                                    break
                                time.sleep(.04)
                        self.assertEqual(job["status"], "completed", job)
                        msg = client.get("/api/chats/" + chat).json()["messages"][-1]
                        receipt = msg["result"]
                        self.assertEqual(receipt["workflow_status"], "report_written", msg)
                        self.assertEqual(receipt["goal_status"], expected, msg)
                        self.assertNotIn("999", msg["content"])
                        if provider == "offline":
                            folder = Path(receipt["study_dir"])
                            frozen = json.loads((folder / "result.json").read_bytes())
                            self.assertEqual(receipt["goal_status"], frozen["goal_status"])
                            self.assertEqual(frozen["answer"], msg["content"])
                            self.assertIn(frozen["answer"], (folder / "research.md").read_text(encoding="utf-8"))
                            self.assertEqual(frozen["evidence_funnel"]["supported_claims"], int(expected == "completed"))
                        else:
                            frozen = client.get("/api/deep/" + receipt["session_id"] + "/state",
                                                params={"revision": receipt["revision"]}).json()
                            self.assertEqual(frozen["goal_status"], expected)
                            self.assertEqual(frozen["findings"]["answer"], msg["content"])
                            self.assertEqual(len(frozen["findings"]["claims"]), int(expected == "completed"))
                            self.assertNotIn("999", json.dumps(frozen["findings"]["claims"]))
                        if expected == "completed":
                            self.assertIn("731", msg["content"].splitlines()[0])
                            self.assertIn(quote, msg["content"])
                        else:
                            self.assertIn("尚缺", msg["content"])
