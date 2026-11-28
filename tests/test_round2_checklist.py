"""R2 action, evidence, memory and retrieval regressions. Model double outputs are explicitly controlled."""

from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from reproproof import history_facts, paper_qa, research_question
from reproproof.analyst import materials
from reproproof.analyst.model import Meter
from reproproof.analyst.service import result_view, start_research
from reproproof.harness import actions, loop
from reproproof.library import LiteratureLibrary
from reproproof.literature_answer import decision
from reproproof.planner import ModelCallError
from reproproof.provider_health import Deferred, Gateway, retry_seconds
from reproproof.source_spans import locate, table_scope


def document(text, *, name="doc", level="abstract"):
    return dict(
        id=name,
        title="Public deterministic control",
        text=text,
        access_level=level,
        public=True,
        version="v1",
    )


def reviewer(
    relation,
    *,
    stance="answered",
    cite=True,
    quote=None,
    choice=None,
    answer="A",
    kind="direct",
    conflict=False,
):
    def call(role, instruction, data, maximum):
        assert (
            not data.get("draft") and "Final answer:" not in data["scientific_question"]
        )
        w = data["windows"][0]
        return dict(
            stance=stance,
            relation=relation,
            scope_match=True,
            conflict=conflict,
            choice=choice,
            answer=answer,
            conditions="Same instrument, material and observation period.",
            evidence_kind=kind,
            gap="No decisive observation in the reviewed period."
            if relation == "uncertain" or stance != "answered"
            else "",
            citations=[
                {"id": w["id"], "quote": quote if quote is not None else w["text"]}
            ]
            if cite
            else [],
        )

    return call


class RoundTwoContracts(unittest.TestCase):
    def test_r201_failed_action_repair_is_not_scientific_unanswerability(self):
        with tempfile.TemporaryDirectory() as path:
            meter = Meter("deepseek", dict(model_calls=5))
            roles = []

            def invalid(role, *args):
                roles.append(role)
                return dict(kind="tool_call", tool_id="absent.source", arguments={})

            meter.call = invalid
            state = start_research(
                dict(
                    question="Identify an installed capability for this workflow.",
                    mode="harness",
                    model_profile="deepseek",
                    corpus_mode="provided",
                    budget=meter.limit,
                ),
                Path(path),
                meter=meter,
            )
            self.assertEqual(roles, ["next_action", "repair_action"])
            self.assertEqual(
                (
                    state["goal_status"],
                    state["execution_status"],
                    state["failure"]["code"],
                ),
                ("failed", "failed", "tool_contract_error"),
            )
            self.assertTrue(
                (Path(state["report"]).parent / "harness-checkpoint.json").is_file()
            )

    def test_r205_literal_json_in_question_and_separate_chinese_final_line(self):
        raw = '文中的 JSON 示例为 {"label":"example"}。实际使用了哪个数据集？\n最终答案：请列在最后一行。'
        spec = research_question.task(raw)
        self.assertIn('{"label":"example"}', spec["question"])
        self.assertNotIn("最后一行", spec["question"])
        self.assertEqual((spec["final_line"], spec["final_prefix"]), (True, "zh"))

    def test_r215_preference_selection_uses_original_user_positions(self):
        row = dict(
            role="user",
            message_id="m",
            text="I prefer reference books with worked examples.",
            time="2023-03-01",
            start=0,
        )

        class Model:
            def call(self, role, instruction, context, maximum):
                self.context = context
                return dict(
                    suggestion="Try a numerical methods workbook.",
                    why="Its worked examples match your preference.",
                    preference_ids=[1],
                )

        reply, proof = history_facts.new_suggestion(
            "Can you recommend a book?", "chat", {}, [row], {}, Model()
        )
        self.assertIn("workbook", reply)
        self.assertEqual(proof["sources"][0]["quote"], row["text"])
        self.assertEqual(proof["suggestion"], "Try a numerical methods workbook.")

    def test_r206_unacknowledged_external_effect_not_submitted_twice(self):
        import json, uuid
        from reproproof.harness.catalog import Catalog
        from reproproof.harness.recovery import resume

        class PowerLoss(BaseException):
            pass

        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            csv = root / "measurements.csv"
            csv.write_text("x,y\n1,3\n2,7\n")
            dataset = Catalog(root).dataset(csv, public=True)
            sid, rid = uuid.uuid4().hex, uuid.uuid4().hex
            spec = {
                "kind": "project",
                "description": "External counted job",
                "input_schema": {"type": "object", "properties": {}},
            }
            req = dict(
                question="Execute the selected numerical job.",
                mode="harness",
                model_profile="deepseek",
                corpus_mode="provided",
                conversation_state=dict(items=[], state_version=1, request_id=rid),
                harness={"tools": ["project.test"], "dataset": dataset},
            )
            m = Meter("deepseek", {})
            m.call = lambda *args: dict(
                kind="tool_call", tool_id="project.test", arguments={}
            )
            with (
                patch.object(Catalog, "entries", return_value={"project.test": spec}),
                patch(
                    "reproproof.orchestration.tasks.delegate", side_effect=PowerLoss()
                ) as side_effect,
            ):
                with self.assertRaises(PowerLoss):
                    start_research(req, root, meter=m, session_id=sid)
                cp = next(
                    (root / "deep-research" / sid).glob("*/harness-checkpoint.json")
                )
                self.assertEqual(
                    json.loads(cp.read_bytes())["pending_effect"]["tool"],
                    "project.test",
                )
                recovered = resume(root, sid, cp.parent.name, rid, m, None)
                self.assertEqual(side_effect.call_count, 1)
                self.assertEqual(recovered["failure"]["code"], "effect_outcome_unknown")

    def test_r204_unmeasured_finite_scope_and_r212_distinct_numeric_operands(self):
        q = "Claim: The gauge predicted future wind.\n(A) SUPPORT\n(B) CONTRADICT\n(C) NOINFO"
        quote = "Wind was never measured in these trials."
        output = paper_qa.resolve(
            research_question.task(q),
            [document(quote)],
            finite=True,
            call=reviewer(
                "uncertain", stance="abstained", kind="explicit_absence", quote=quote
            ),
        )
        self.assertEqual((output["stance"], output["choice"]), ("answered", "C"))
        item = dict(value=21, quote="Pat is 21 years old", message_id="m")
        r = dict(
            stance="answered",
            answer="0",
            left="person one",
            right="person two",
            fields=[{**item, "name": "person one"}, {**item, "name": "person two"}],
        )
        _, proof = history_facts.bind(
            "Age difference?",
            "difference",
            {},
            r,
            [
                dict(
                    message_id="m",
                    text=item["quote"],
                    start=0,
                    time="2023-05-01",
                    role="user",
                )
            ],
            {},
            "chat",
        )
        self.assertNotEqual(proof["stance"], "answered")

    def test_r210_r220_candidate_scope_and_replay(self):
        from reproproof.analyst import retrieval

        docs = [
            dict(
                id=str(i),
                title=f"method {i}",
                text="strain gauge calibration " * 5 + str(i),
            )
            for i in range(110)
        ]
        index = retrieval.BM25(docs)
        base, _ = retrieval.candidate_pool(index, "method 24", [], depth=100)
        entity, _ = retrieval.candidate_pool(
            index, "method 24", [], depth=110, channel="entity"
        )
        latent, _ = retrieval.candidate_pool(
            index, "method 24", [], depth=110, channel="latent"
        )
        self.assertEqual(entity[:50], base[:50])
        self.assertEqual(latent[:50], base[:50])
        self.assertEqual(len(set(latent)), 110)
        with self.assertRaises(ValueError):
            retrieval.candidate_pool(index, "question", [], channel="outside")

    def test_r201_action_and_source_namespaces(self):
        entries = {
            k: dict(input_schema=v[1])
            for k, v in loop.CORE.items()
            if k != "research.search"
        }
        bound = {
            "kind": "tool_call",
            "tool_id": "research.read",
            "arguments": {"focus": {"lib_a": "question"}},
        }
        self.assertEqual(
            actions.normalize(bound, entries, {"lib_a"})["arguments"],
            bound["arguments"],
        )
        self.assertEqual(
            actions.normalize(
                {"action": "use", "id": "research.read"}, entries, {"lib_a"}
            )["id"],
            "research.read",
        )
        for bad in (
            {"action": "research.read", "id": "lib_a"},
            {"kind": "tool_call", "tool_id": "lib_a"},
            {"action": "search_papers"},
            {**bound, "arguments": {"focus": {"outside": "question"}}},
            {**bound, "arguments": {}},
        ):
            with (
                self.subTest(bad=bad),
                self.assertRaises(actions.ContractError) as error,
            ):
                actions.normalize(bad, entries, {"lib_a"})
            self.assertIn("field", error.exception.detail)

    def test_r202_r204_relation_bound_to_proposition_and_original_sources(self):
        q = "Did the blue gauge show increased readings?\n(A) yes\n(B) no\n(C) maybe"
        spec = research_question.task(q)
        for relation, quote, label in [
            ("supports", "The blue gauge recorded a significant increase.", "A"),
            ("refutes", "The blue gauge recorded a decrease.", "B"),
            (
                "uncertain",
                "The authors could not distinguish an effect from noise.",
                "C",
            ),
        ]:
            d = paper_qa.resolve(
                spec,
                [document(quote)],
                finite=True,
                call=reviewer(
                    relation,
                    kind="gap" if label == "C" else "direct",
                    cite=label != "C",
                ),
            )
            self.assertEqual(
                (d["choice"], d["stance"], d["execution_status"]),
                (label, "answered", "completed"),
            )
            self.assertEqual(
                [
                    k
                    for k in spec["choices"]
                    if paper_qa.checked_label(d, k, q, spec["choices"])
                ],
                [label],
            )
            self.assertFalse(
                paper_qa.checked_label(
                    d, label, q.replace("blue", "green"), spec["choices"]
                )
            )
            self.assertFalse(
                paper_qa.checked_label(
                    d, label, q, spec["choices"], {"doc": "wrong-version"}
                )
            )
            old = decision(
                spec["choices"],
                dict(stance="answered", choice=label, source="s", quote=quote),
                {"s": quote},
            )
            self.assertNotEqual(old["stance"], "answered")
        partial = paper_qa.resolve(
            spec,
            [document("The gauge was not tested.")],
            finite=False,
            call=reviewer("uncertain", cite=False, kind="gap"),
        )
        self.assertNotEqual(partial["stance"], "answered")
        empty = paper_qa.resolve(
            spec,
            [document("title", level="metadata")],
            finite=True,
            call=lambda *a: self.fail("no source"),
        )
        self.assertEqual(empty["stance"], "abstained")

    def test_r203_r211_cutoff_absence_and_conflicting_conditions(self):
        spec = research_question.task(
            "Which component was NOT detected?\n(A) Tin\n(B) Silver"
        )
        text = "Tin and copper were detected. Silver was not detected under the calibrated condition."
        d = paper_qa.resolve(
            spec,
            [document(text)],
            finite=True,
            call=reviewer(
                "supports",
                choice="A",
                quote="Tin and copper were d",
                kind="explicit_absence",
            ),
        )
        self.assertFalse(d["evidence_checks"]["label_supported"])
        valid = paper_qa.resolve(
            spec,
            [document(text)],
            finite=True,
            call=reviewer(
                "supports",
                choice="B",
                quote="Silver was not detected under the calibrated condition.",
                kind="explicit_absence",
            ),
        )
        self.assertEqual(valid["choice"], "B")
        clash = paper_qa.resolve(
            spec,
            [
                document(text),
                document("Silver was detected in a separate condition.", name="other"),
            ],
            finite=True,
            call=reviewer(
                "supports", choice="B", kind="explicit_absence", conflict=True
            ),
        )
        self.assertFalse(clash["evidence_checks"]["label_supported"])

    def test_r205_r207_render_and_whitespace_spans(self):
        q = "Only use the provided paper. End with one line: Final answer: <short answer>.\nWhich method was evaluated?"
        spec = research_question.task(q)
        self.assertEqual(spec["question"], "Which method was evaluated?")
        self.assertTrue(spec["final_line"])
        original = "The north gauge measured 9.2\u00a0m/s."
        d = paper_qa.resolve(
            spec,
            [document(original)],
            finite=True,
            call=reviewer(
                "supports", answer="north gauge", quote=original.replace("\u00a0", " ")
            ),
        )
        cite = d["citations"][0]
        self.assertEqual(original[cite["start"] : cite["end"]], original)
        self.assertTrue(d["text"].endswith("Final answer: north gauge"))
        self.assertIsNone(locate(original, "9.3 m/s"))
        self.assertIsNone(locate("same. same.", "same."))
        self.assertEqual(locate("same. same.", "same.", start=6, end=11), (6, 11))
        self.assertGreater(
            table_scope("label | value\nA | 5\n* measured in seconds\n", 14, 19)[1], 20
        )

    def test_r206_recover_format_read_once_without_replaying_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lib = LiteratureLibrary(root / "library.sqlite")
            text = "The study recorded exactly 20 verified trials."
            pid = lib.ingest(
                [
                    dict(
                        title="Test report",
                        provider="crossref",
                        public=True,
                        abstract=text,
                        access_level="abstract",
                    )
                ]
            )["paper_ids"][0]
            m = Meter("deepseek", dict(model_calls=12, papers_to_read=4))
            seen = []

            def call(role, system, ctx, *args):
                if role.endswith("locate_evidence"):
                    seen.append(role)
                    if len(seen) == 1:
                        raise ModelCallError("trailing content", "invalid_json")
                    return dict(facts=[dict(answer="20", excerpt=0, quote=text)])
                if role == "verify_conclusion":
                    return reviewer("supports", answer="20", choice="A")(
                        role, system, ctx, 900
                    )
                self.fail(role)

            m.call = m._once = call
            s = start_research(
                dict(
                    question="How many trials did the paper report?\n(A) 20\n(B) 12",
                    materials=["library:" + pid],
                    corpus_mode="provided",
                    model_profile="deepseek",
                    mode="harness",
                    budget=m.limit,
                ),
                root,
                meter=m,
            )
            rs = s["harness"]["actions"]
            self.assertEqual([v["status"] for v in rs], ["failed", "observed"])
            self.assertTrue(rs[0]["retryable"])
            self.assertEqual(rs[0]["arguments"], rs[1]["arguments"])
            self.assertEqual(s["decision"]["choice"], "A")

    def test_r208_shared_cooldown_single_probe_and_cache_scope(self):
        now = [1000.0]

        class Limit(ValueError):
            status = "rate_limited"
            retry_after = 70

        calls = []

        def fetch(provider, query, depth):
            calls.append(provider)
            if len(calls) == 1:
                raise Limit()
            return [{"id": query}]

        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "test.sqlite"
            g = Gateway(path, clock=lambda: now[0])
            other = Gateway(path, clock=lambda: now[0])
            try:
                with self.assertRaises(Limit):
                    g.query("lab", "q", 2, fetch)
                with self.assertRaises(Deferred):
                    other.query("lab", "q", 2, fetch)
                self.assertEqual(other.query("healthy", "q", 2, fetch)[1], "provider")
                now[0] += 71
                self.assertEqual(
                    g.query("lab", "q", 2, fetch, scope="a")[1], "provider"
                )
                self.assertEqual(g.query("lab", "q", 2, fetch, scope="a")[1], "cache")
                self.assertEqual(
                    g.query("lab", "q", 2, fetch, scope="b")[1], "provider"
                )
            finally:
                g.db.close()
                other.db.close()
        self.assertEqual(retry_seconds("91"), 91)

    def test_r209_query_vs_backend_units_and_second_query(self):
        m = Meter("deepseek", dict(search_requests=5))
        with (
            tempfile.TemporaryDirectory() as t,
            patch("reproproof.papers._search_one", return_value=[]) as transport,
        ):
            materials.discover("gauge", m, 3, Path(t))
            materials.discover("strain", m, 3, Path(t))
            self.assertEqual(
                (
                    transport.call_count,
                    m.searches,
                    m.discovery_requests,
                    m.search_rounds,
                ),
                (5, 5, 5, 2),
            )
            self.assertEqual(m.summary()["provider_http_requests"], 0)

    def test_r217_r218_r219_unanswerable_is_not_a_failed_read_or_cross_paper_task(self):
        task = research_question.task(
            "Only use the provided paper. Answer in English. End with one line: Final answer: Unanswerable.\nWhich baseline systems did this paper compare?"
        )
        self.assertTrue(research_question.paper_fact(task, "", True))
        saved = paper_qa.resolve(
            task,
            [document("This paper lists no system names.")],
            finite=True,
            call=reviewer(
                "uncertain", stance="unanswerable", answer="", cite=False, kind="gap"
            ),
        )
        self.assertEqual(
            (saved["goal_status"], saved["execution_status"]),
            ("unanswerable", "completed"),
        )
        self.assertTrue(saved["text"].endswith("Final answer: Unanswerable"))
        self.assertEqual(result_view({"status": "completed"})["goal_status"], "unknown")
        self.assertFalse(
            research_question.paper_fact(
                research_question.task("Compare methods across papers?"), "", True
            )
        )

    def test_r212_r213_r214_r216_host_values_time_and_event_unit(self):
        q = "Current question date: 2024-01-03\nWhat percentage?"
        data = [
            dict(
                message_id="m1",
                start=3,
                text="Women hold 20 positions.",
                role="user",
                time="2024-01-02",
            ),
            dict(
                message_id="m2",
                start=0,
                text="There are 100 positions.",
                role="user",
                time="2024-01-02",
            ),
        ]
        facts = [
            dict(name=n, value=v, quote=d["text"], message_id=d["message_id"])
            for n, v, d in zip(("part", "total"), (20, 100), data)
        ]
        reply, proof = history_facts.bind(
            q,
            "ratio",
            {},
            dict(
                fields=facts, stance="answered", numerator="part", denominator="total"
            ),
            data,
            {},
            "chat",
        )
        self.assertEqual(proof["calculation"]["result"], "20")
        for d, amount in zip(data, (350000, 400000)):
            d.update(text=f"Preapproval was {amount}.")
        data[1]["time"] = "2024-01-03"
        vals = [
            dict(
                name="amount",
                entity="same loan",
                value=v,
                quote=d["text"],
                message_id=d["message_id"],
            )
            for v, d in zip((350000, 400000), data)
        ]
        reply, proof = history_facts.bind(
            q,
            "value",
            {},
            dict(
                entity="same loan",
                target_attribute="amount",
                fields=vals,
                stance="answered",
                answer="350000",
            ),
            data,
            {},
            "chat",
        )
        self.assertTrue(reply.startswith("400000"))
        self.assertEqual(proof["calculation"]["superseded"], ["m1"])
        self.assertEqual(
            history_facts.weekend(date(2024, 1, 2)),
            (date(2023, 12, 30), date(2023, 12, 31)),
        )
        self.assertEqual(
            history_facts.event_day(None, "I serviced it last Saturday.", "2024-01-02"),
            date(2023, 12, 30),
        )
        event = dict(
            message_id="m1",
            key="repair meter",
            entity="meter",
            status="completed",
            quote="I repaired the meter yesterday.",
        )
        data[0]["text"] = event["quote"]
        _, proof = history_facts.bind(
            q,
            "count",
            dict(window_days=14),
            dict(events=[event, event], stance="answered", coverage_complete=True),
            data,
            {"event_sweep": dict(hits=["m1"], truncated=False)},
            "chat",
        )
        self.assertEqual(len(proof["calculation"]["events"]), 1)
        self.assertEqual(
            history_facts.requested("Can you recommend a film?"), "recommendation"
        )
        self.assertNotEqual(
            history_facts.requested("What did you recommend earlier?"), "recommendation"
        )
