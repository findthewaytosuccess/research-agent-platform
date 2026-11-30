"""Validate source coverage, published citations and unchanged positive evidence at the regular entry points."""

import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
import uuid
import zipfile

from fastapi.testclient import TestClient
from reproproof import paper_qa, research_question
from reproproof.analyst.model import Meter
from reproproof.api import create_app


def verdict(stance, answer, kind, citations):
    return dict(
        stance=stance,
        answer=answer,
        relation="uncertain" if stance == "unanswerable" else "supports",
        scope_match=True,
        conflict=False,
        evidence_kind=kind,
        conditions="The supplied source",
        gap="The source gives no duration." if stance != "answered" else "",
        citations=citations,
    )


class PaperEvidenceRoles(unittest.TestCase):
    def setUp(self):
        self.question = "Only use the provided paper. Answer in English. End with one line: Final answer: <short answer>.\nHow long was the duration of the pilot study?"
        self.spec = research_question.task(self.question)

    def check(
        self, body, quoted, stance="unanswerable", kind="gap", answer="Unanswerable"
    ):
        paper = dict(
            id="p",
            title="Pilot study",
            url="https://example.org/pilot",
            text=body,
            access_level="fulltext",
        )

        def call(role, task, ctx, maximum):
            return verdict(
                stance, answer, kind, [dict(id=ctx["windows"][0]["id"], quote=quoted)]
            )

        return paper_qa.resolve(
            self.spec,
            [paper],
            finite=True,
            call=call,
            register=lambda p, a, b: {
                "evidence_id": f"ev-{a}-{b}",
                "artifact_ref": "original@1",
            },
        ), paper

    def test_context_remains_recoverable_without_becoming_an_answer_citation(self):
        text = "Three gauges were installed for the pilot study."
        d, p = self.check(text, text)
        self.assertEqual(d["answer"]["text"], "Unanswerable")
        self.assertTrue(d["text"].endswith("Final answer: Unanswerable"))
        self.assertEqual(d["evidence"], [])
        self.assertEqual(d["citations"], [])
        span = d["review_context"][0]
        self.assertNotIn(span["evidence_id"], d["text"])
        self.assertIn("https://example.org/pilot", d["text"])
        self.assertEqual(span["quote"], p["text"][span["start"] : span["end"]])
        self.assertEqual(span["sha256"], hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(d["reviewed_sources"], ["p"])
        self.assertEqual(d["evidence_checks"]["supporting_span_count"], 0)
        self.assertEqual(paper_qa.citation_view(self.spec, d, [p]), d)

    def test_actual_limit_and_positive_results_keep_their_citations(self):
        limitation = "The pilot study duration was not measured."
        d, _ = self.check(limitation, limitation, kind="explicit_absence")
        self.assertTrue(d["citations"])
        self.assertFalse(d["review_context"])
        self.assertIn(d["citations"][0]["evidence_id"], d["text"])
        text = "The pilot study lasted 19 days."
        positive, _ = self.check(
            text, text, stance="answered", kind="direct", answer="19 days"
        )
        self.assertIn("19 days", positive["text"])
        self.assertEqual(positive["citations"][0]["quote"], text)

    def test_scope_and_document_version_are_checked_on_replay(self):
        text = "Three gauges were installed."
        d, p = self.check(text, text)
        old = {**d, "citations": d["review_context"]}
        del old["review_context"]
        with self.assertRaisesRegex(ValueError, "snapshot"):
            paper_qa.citation_view(self.spec, d, [p, {**p, "id": "new"}])
        with self.assertRaisesRegex(ValueError, "snapshot"):
            paper_qa.citation_view(self.spec, old, [{**p, "text": "Altered paper."}])
        with self.assertRaisesRegex(ValueError, "original span"):
            paper_qa.citation_view(
                self.spec,
                {**old, "citations": [{**old["citations"][0], "quote": "Invented"}]},
                [p],
            )

    def multiwindow(self, mode):
        text = "".join(
            f"Station {i:02d} measures a distinct north or south sample at a calibrated location. "
            for i in range(55)
        )
        paper = dict(id="p", title="Farm survey", access_level="fulltext", text=text)
        seen = []

        def call(role, system, ctx, maximum):
            ids = [v["id"] for v in ctx["windows"]]
            self.assertFalse(set(ids).intersection(i for batch in seen for i in batch))
            seen.append(ids)
            if len(seen) == 1:
                return verdict(
                    "partial",
                    "Station samples were measured, and a duration is still missing.",
                    "direct",
                    [{"id": ids[0]}],
                )
            if mode == "bad_schema":
                return {"citations": []}
            if mode == "wrong_batch":
                return verdict("answered", "19 days", "direct", [{"id": seen[0][0]}])
            return verdict("unanswerable", "", "gap", [])

        d = paper_qa.resolve(self.spec, [paper], finite=True, call=call, capacity=6500)
        self.assertGreater(len(seen), 1)
        return d

    def test_last_section_cannot_erase_an_already_supported_partial_answer(self):
        d = self.multiwindow("valid")
        self.assertEqual(d["goal_status"], "partial")
        self.assertTrue(d["evidence_checks"]["complete_text"])
        self.assertIn("Station samples", d["answer"]["text"])
        self.assertTrue(d["citations"])

    def test_invalid_supplemental_schema_and_unseen_id_do_not_certify_coverage(self):
        for mode, code in (
            ("bad_schema", "invalid_verdict_schema"),
            ("wrong_batch", "citation_outside_reviewed_batch"),
        ):
            with self.subTest(mode):
                d = self.multiwindow(mode)
                self.assertEqual(d["stance"], "partial")
                self.assertFalse(d["evidence_checks"]["complete_text"])
                self.assertEqual(
                    d["evidence_checks"]["supplemental_review_error"], code
                )

    def test_scalar_checks_respect_scale_units_and_exclude_references(self):
        from reproproof.paper_quantities import scalar_check

        def check(value, text, question="What was the size?"):
            return scalar_check(
                question,
                value,
                [{"source": "p", "quote": text, "start": 0, "end": len(text)}],
            )["status"]

        self.assertEqual(
            check("8k", "Experiment #8 compares 32k and 64k settings."), "unverified"
        )
        self.assertEqual(check("8k", "The chosen size was 8,000 tokens."), "direct")
        self.assertEqual(check("5", "There were five observations."), "direct")
        self.assertEqual(check("250 ms", "The delay was 0.25 seconds."), "direct")
        self.assertEqual(
            check(
                "250",
                "The measured delay was 250 seconds.",
                "How many milliseconds did it take?",
            ),
            "unverified",
        )
        self.assertEqual(check("4%", "The result was 4 seconds."), "unverified")

    def test_count_of_another_entity_does_not_answer_a_missing_measurement(self):
        self.spec = research_question.task("How many layers are in the neural network?")
        quote = "The network consists of two cascaded components."
        answer = "The paper does not state a total number of layers; it describes two cascaded components."
        d, _ = self.check(quote, quote, stance="answered", kind="direct", answer=answer)
        self.assertEqual(d["stance"], "unanswerable")
        self.assertFalse(d["citations"])
        self.assertTrue(d["review_context"])
        self.assertNotIn("numeric_support", d["evidence_checks"])
        # An unrelated limitation does not invalidate the requested measurement.
        d, _ = self.check(
            "The network has five layers.",
            "The network has five layers.",
            stance="answered",
            kind="direct",
            answer="The paper does not report latency, but the network has five layers.",
        )
        self.assertEqual(d["stance"], "answered")
        self.assertEqual(d["evidence_checks"]["numeric_support"]["status"], "direct")
        self.assertTrue(
            paper_qa.answer_reports_gap(
                "网络有多少层？", "作者未报告网络层数，但提到两个子模块。"
            )
        )

    def test_complete_scoped_author_limitation_can_resolve_a_partial_gap(self):
        self.spec = research_question.task("How many questions does CedarBench contain? Final answer: <short answer>.")
        quote = "The authors did not report the number of questions in CedarBench."
        for stance in ("partial", "unanswerable", "abstained"):
            with self.subTest(stance=stance):
                good, _ = self.check(quote, quote, stance=stance, kind="explicit_absence", answer="Not reported")
                self.assertEqual(good["stance"], "unanswerable")
                self.assertEqual(good["citations"][0]["quote"], quote)
        unrelated = "The authors did not report wind speed."
        bad, _ = self.check(unrelated, unrelated, stance="partial", kind="explicit_absence", answer="Not reported")
        self.assertEqual(bad["stance"], "partial")

    def test_formatted_count_matches_the_requested_object_and_original_sentence(self):
        self.spec = research_question.task("How many questions does AtlasBench contain? End with one line: Final answer: <short answer>.")
        for text, expected in (("AtlasBench contains 31 questions.", "answered"),
                               ("AtlasBench contains 31 participants who answered questions.", "partial"),
                               ("AtlasBench's training split contains 31 questions.", "partial"),
                               ("OtherBench contains 31 questions; AtlasBench contains 52 questions.", "partial")):
            with self.subTest(source=text):
                result, _ = self.check(text, text, stance="answered", kind="direct", answer="31")
                self.assertEqual(result["stance"], expected)
                self.assertEqual(bool(result["citations"]), expected == "answered")

    def test_formatted_count_accepts_a_spelled_out_quantity_in_its_own_sentence(self):
        self.spec = research_question.task("How many questions does CedarBench contain? Final answer: <short answer>.")
        quote = "CedarBench contains five questions."
        result, _ = self.check(quote, quote, stance="answered", kind="direct", answer="5")
        self.assertEqual(result["stance"], "answered")
        proof = result["evidence_checks"]["numeric_support"]["count_evidence"]
        self.assertEqual(proof["quote"], quote)

    def test_scalar_can_be_recomputed_only_from_bound_operands_for_an_arithmetic_question(
        self,
    ):
        from reproproof.paper_quantities import scalar_check

        def span(ref, text):
            return dict(window_id=ref, source=ref, quote=text, start=0, end=len(text))

        cites = [
            span("a", "The revised delay was 9 ms."),
            span("b", "The prior delay was 5 ms."),
        ]
        d = dict(
            operation="difference",
            operands=[dict(id="a", value="9 ms"), dict(id="b", value="5 ms")],
        )
        self.assertEqual(
            scalar_check("What was the difference?", "4 ms", cites, d)["status"],
            "recomputed",
        )
        self.assertEqual(
            scalar_check("What was the optimum setting?", "4 ms", cites, d)["status"],
            "unverified",
        )
        self.assertEqual(
            scalar_check("What was the difference?", "4 seconds", cites, d)["status"],
            "unverified",
        )
        d["operands"][1] = {"id": "other", "value": "5 ms"}
        self.assertEqual(
            scalar_check("What was the difference?", "4 ms", cites, d)["status"],
            "unverified",
        )

    def test_unsupported_numeric_answer_reads_again_and_preserves_only_verified_result(
        self,
    ):
        q = research_question.task("What size worked best in the paper?")
        text = "Experiments #8 and #6 compared several sizes. In the selected run, the size was 8,000 tokens."
        paper = dict(
            id="p", title="Public test note", access_level="fulltext", text=text
        )
        for repair in (False, True):
            calls = []

            def decide(role, instruction, ctx, maximum):
                calls.append(role)
                item = ctx["windows"][0]
                quote = (
                    text.split(". ")[0] + "."
                    if len(calls) == 1 or not repair
                    else text.split(". ")[1]
                )
                return verdict(
                    "answered", "8k", "direct", [dict(id=item["id"], quote=quote)]
                )

            d = paper_qa.resolve(q, [paper], finite=True, call=decide)
            self.assertEqual(calls, ["verify_conclusion", "verify_numeric_evidence"])
            self.assertEqual(d["stance"], "answered" if repair else "partial")
            if repair:
                self.assertEqual(
                    d["evidence_checks"]["numeric_support"]["status"], "direct"
                )
            else:
                self.assertNotIn("8k", d["text"])
                self.assertFalse(d["citations"])
                self.assertTrue(d["review_context"])

    def test_reader_budget_denial_survives_tool_observation_and_research_result(self):
        from reproproof.analyst.model import BudgetError
        from reproproof.analyst.service import start_research
        from reproproof.library import LiteratureLibrary

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with LiteratureLibrary(root / "library.sqlite") as lib:
                paper = lib.ingest(
                    [
                        dict(
                            title="Calibration study",
                            provider="public",
                            public=True,
                            url="https://example.org/calibration",
                            access_level="abstract",
                            abstract="The study used two instruments.",
                        )
                    ]
                )["paper_ids"][0]
            meter = Meter(
                "deepseek", dict(model_calls=8, papers_to_read=4, search_requests=0)
            )
            error = BudgetError(
                "Frozen evaluation allocation reached before sending request"
            )
            with patch.object(meter, "_once", side_effect=error) as requests:
                state = start_research(
                    dict(
                        question=self.question,
                        model_profile="deepseek",
                        mode="harness",
                        corpus_mode="provided",
                        materials=["library:" + paper],
                    ),
                    root,
                    meter=meter,
                )
            self.assertEqual(requests.call_count, 1)
            self.assertEqual(state["decision"]["failure"]["code"], "budget_exhausted")
            self.assertEqual(state["execution_status"], "failed")
            self.assertEqual(
                state["harness"]["actions"][-1]["failure_code"], "budget_exhausted"
            )
            self.assertFalse(state["harness"]["actions"][-1]["retryable"])

    def test_http_chat_report_and_archive_preserve_the_same_evidence_roles(self):
        with TemporaryDirectory() as tmp:
            app = create_app(out=Path(tmp), auth_required=False)
            with TestClient(
                app,
                base_url="http://localhost:8765",
                headers={"Origin": "http://localhost:8765"},
            ) as client:
                quote = "Three gauges were installed for the pilot study."
                lib = app.state.workbench.library
                pid = lib.ingest(
                    [
                        dict(
                            title="Public synthetic pilot",
                            provider="crossref",
                            public=True,
                            access_level="abstract",
                            url="https://example.org/pilot",
                            abstract=quote,
                        )
                    ]
                )["paper_ids"][0]
                chat = client.post("/api/chats", json={}).json()["id"]

                def policy(meter, role, system, ctx, maximum):
                    if role.endswith("locate_evidence"):
                        return {"facts": []}
                    if role == "verify_conclusion":
                        return verdict(
                            "unanswerable",
                            "",
                            "gap",
                            [{"id": ctx["windows"][0]["id"], "quote": quote}],
                        )
                    raise AssertionError(role)

                with patch.object(Meter, "_once", policy):
                    result = client.post(
                        "/api/conversation-study",
                        json=dict(
                            chat_id=chat,
                            request_id=uuid.uuid4().hex,
                            request=dict(
                                question=self.question,
                                model_profile="deepseek",
                                mode="harness",
                                corpus_mode="provided",
                                materials=["library:" + pid],
                            ),
                        ),
                    )
                    self.assertEqual(result.status_code, 202, result.text)
                    until = time.monotonic() + 10
                    while time.monotonic() < until:
                        job = client.get("/api/jobs/" + result.json()["id"]).json()
                        if job["status"] in {"completed", "cancelled", "failed"}:
                            break
                        time.sleep(0.05)
                    self.assertEqual(job["status"], "completed", job)
                msg = client.get("/api/chats/" + chat).json()["messages"][-1]
                meta = msg["result"]
                route = "/api/deep/" + meta["session_id"]
                state = client.get(
                    route + "/state", params={"revision": meta["revision"]}
                ).json()
                d = state["decision"]
                self.assertEqual(meta["decision"], d)
                self.assertEqual(msg["content"], d["text"])
                self.assertFalse(d["citations"])
                self.assertFalse(state["findings"]["claims"])
                span = d["review_context"][0]
                eid = span["evidence_id"]
                archive = client.get(
                    route + "/export", params={"revision": meta["revision"]}
                )
                self.assertEqual(archive.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
                    self.assertEqual(
                        json.loads(z.read("research_summary.json"))["decision"], d
                    )
                    self.assertIn('id="e-' + eid + '"', z.read("evidence.md").decode())
                    self.assertIn(
                        "evidence.md#e-" + eid, z.read("research_report.md").decode()
                    )
                    self.assertEqual(
                        json.loads(z.read("papers.json"))[span["paper_id"]]["sha256"],
                        span["sha256"],
                    )
