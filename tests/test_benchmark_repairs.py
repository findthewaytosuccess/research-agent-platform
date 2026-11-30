"""Failures reproduced at both native research entry points and the cold-history read path."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from reproproof.agent import run_agent
from reproproof.analyst.model import Meter
from reproproof.analyst.service import start_research
from reproproof.analyst import retrieval
from reproproof.harness import loop
from reproproof.literature_answer import decision, options, score_choices
from reproproof import history_answer
from reproproof.chat_store import ChatStore
from reproproof.conversation_store import Memory

QUESTION = "Answer this literature question from the paper. How many trials did it report?\n(A) 20\n(B) 80\n(C) Insufficient information to answer the question"
QUOTE = "The study reports 20 independently verified trials."


class BenchmarkRepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_selected_choices_reach_the_attached_document_without_task_keywords(self):
        paper = self.root / "observation.txt"
        paper.write_text("The telescope used a glass prism to split the light.", encoding="utf-8")
        question = "Which instrument?\n(A) Prism\n(B) Mirrors"
        result = run_agent(question, self.root / "out", sources=[paper], source_scope="selected",
                           provider="offline", intent_provider="offline", network=False, embedding="lexical")
        self.assertEqual(result["intent"]["intent"], "evidence_review")
        self.assertGreater(result["retrieved_chunks"], 0)
        self.assertEqual(result["decision"]["stance"], "abstained")
        import json
        hits = json.loads((Path(result["study_dir"]) / "retrieval.json").read_bytes())
        self.assertEqual(hits[0]["retrieval_mode"], "explicit_single_excerpt")
        self.assertEqual(hits[0]["bm25_score"], 0)

    def test_repeated_source_session_keeps_both_dates_and_legacy_ids(self):
        import uuid
        from scripts.evaluate_benchmark_repairs import import_history

        store = ChatStore(self.root / "repeated.sqlite")
        memory = Memory(store)
        def session_on(date, text):
            return {"id": "repeated", "date": date, "turns": [{"role": "user", "content": text}]}

        case = {"id": "test-question", "sessions": [
            session_on("2024/01/01", "First note."), session_on("2024/03/01", "Later note."),
        ]}
        chat, ids = import_history(memory, store, case)
        retry_chat, retry_ids = import_history(memory, store, case)
        self.assertNotEqual(chat, retry_chat)
        self.assertTrue(set(ids).isdisjoint(retry_ids))
        self.assertEqual(list(retry_ids.values()), list(ids.values()))
        legacy = uuid.uuid5(uuid.NAMESPACE_URL, "test-question/repeated/0").hex
        self.assertEqual(ids[legacy], "repeated")
        self.assertEqual(list(ids.values()), ["repeated", "repeated"])
        with memory.db() as db:
            messages = db.execute("SELECT id, content, created_at FROM messages WHERE chat_id=? ORDER BY created_at", (chat,)).fetchall()
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["id"], legacy)
        self.assertTrue(messages[0]["content"].endswith("First note."))
        self.assertTrue(messages[1]["content"].endswith("Later note."))
        self.assertNotEqual(messages[0]["created_at"], messages[1]["created_at"])

    def test_real_tools_can_read_after_scholarly_search(self):
        m = Meter("deepseek", dict(model_calls=8, total_tokens=12000))

        def model(role, task, ctx, *args):
            if role == "paper_query":
                return {"query": "verified numerical trials"}
            if role == "verify_conclusion":
                observed = ctx["quotes"][0]
                return dict(
                    complete=True,
                    answer="20",
                    decision=dict(
                        stance="answered",
                        choice="A",
                        source=observed["evidence"],
                        quote=QUOTE,
                    ),
                )
            if role.endswith("locate_evidence"):
                return dict(facts=[dict(answer="20 trials", excerpt=0, quote=QUOTE)])
            return {"action": "search_catalog", "query": "papers"}

        m.call = m._once = model
        doc = dict(
            id="p1",
            title="Verified numerical trials",
            text=QUOTE,
            access_level="fulltext",
            public=True,
        )
        with patch.object(
            loop.materials, "discover", return_value=([doc], [["test", 1]])
        ) as search:
            s = start_research(
                dict(
                    question=QUESTION,
                    model_profile="deepseek",
                    mode="harness",
                    corpus_mode="online",
                    budget=m.limit,
                ),
                self.root,
                meter=m,
            )
        self.assertEqual(search.call_count, 1)
        self.assertEqual(
            [r["tool"] for r in s["harness"]["actions"]],
            ["research.search", "research.read"],
        )
        self.assertEqual(s["decision"]["choice"], "A", s.get("errors"))
        self.assertEqual(s["goal_status"], "answered")
        self.assertTrue(s["decision"]["evidence"])

    def test_completed_http_job_persists_goal_and_grounded_choice_in_chat(self):
        import time, uuid
        from fastapi.testclient import TestClient
        from reproproof.api import create_app

        app = create_app(out=self.root, auth_required=False)
        with TestClient(
            app,
            base_url="http://localhost:8765",
            headers={"Origin": "http://localhost:8765"},
        ) as client:
            host = app.state.workbench
            paper = host.library.ingest(
                [
                    dict(
                        title="Synthetic numerical report",
                        provider="crossref",
                        url="https://example.org/paper",
                        abstract=QUOTE,
                        access_level="abstract",
                        public=True,
                    )
                ]
            )["paper_ids"][0]
            chat = client.post("/api/chats", json={}).json()["id"]

            def policy(meter, role, task, ctx, *args):
                if role.endswith("locate_evidence"):
                    return dict(
                        facts=[dict(answer="20 trials", excerpt=0, quote=QUOTE)]
                    )
                if role == "verify_conclusion":
                    return dict(
                        complete=True,
                        answer="20",
                        decision=dict(
                            stance="answered",
                            choice="A",
                            source=ctx["quotes"][0]["evidence"],
                            quote=QUOTE,
                        ),
                    )
                raise AssertionError(role)

            with patch.object(Meter, "_once", policy):
                job = client.post(
                    "/api/conversation-study",
                    json=dict(
                        chat_id=chat,
                        request_id=uuid.uuid4().hex,
                        request=dict(
                            question=QUESTION,
                            mode="harness",
                            model_profile="deepseek",
                            corpus_mode="provided",
                            materials=["library:" + paper],
                        ),
                    ),
                )
                self.assertEqual(job.status_code, 202, job.text)
                jid = job.json()["id"]
                until = time.monotonic() + 12
                while time.monotonic() < until:
                    progress = client.get("/api/jobs/" + jid).json()
                    if progress["status"] in {"failed", "completed", "cancelled"}:
                        break
                    time.sleep(0.04)
                self.assertEqual(progress["status"], "completed", progress)
            msg = client.get("/api/chats/" + chat).json()["messages"][-1]
            self.assertEqual(
                (msg["result"]["workflow_status"], msg["result"]["goal_status"]),
                ("report_written", "answered"),
            )
            self.assertIn("https://example.org/paper", msg["content"])
            self.assertTrue(msg["content"].endswith("Final answer: A"))
            frozen = client.get(
                "/api/deep/" + msg["result"]["session_id"] + "/state",
                params={"revision": msg["result"]["revision"]},
            ).json()
            self.assertEqual(frozen["decision"], msg["result"]["decision"])

    def test_readable_but_inconclusive_primary_sources_trigger_a_new_native_search(
        self,
    ):
        docs = [
            dict(
                id=f"p{i}",
                title=f"Trials literature {i}",
                provider="fixture",
                doi="",
                arxiv_id="",
                access_level="fulltext",
                text="The paper describes trials and methods, but gives no count.",
                public=True,
            )
            for i in range(2)
        ]
        with (
            patch(
                "reproproof.papers.discover_papers",
                return_value=dict(papers=docs, providers=[], errors=[]),
            ) as search,
            patch(
                "reproproof.papers.fetch_paper", side_effect=lambda paper, *args: paper
            ),
            patch("reproproof.web_search.search_web", return_value={"results": []}),
        ):
            result = run_agent(
                QUESTION,
                self.root / "quality",
                provider="offline",
                network=True,
                embedding="lexical",
                max_rounds=2,
            )
        self.assertEqual(search.call_count, 2, result)
        self.assertEqual(result["goal_status"], "abstained")
        self.assertGreater(result["evidence_funnel"]["passages"], 0)

    def test_deep_read_uses_unseen_sections_and_respects_exhausted_acquisition(self):
        from reproproof.harness.literature import next_evidence_action

        q = "How many trials were reported?"
        paper = dict(
            id="p",
            title="Trials",
            access_level="fulltext",
            text="Observation of trials. " * 300,
        )
        rec = [dict(tool="research.read", arguments={"focus": {"p": q}})]
        card = {"p": {"facts": {}, "inspected": [[0, 950]]}}
        plan, args = next_evidence_action(q, [paper], card, rec, False, 1, set(), set())
        self.assertEqual(plan["id"], "research.read")
        self.assertNotEqual(args["focus"]["p"], q)
        plan, _ = next_evidence_action(
            q,
            [{**paper, "access_level": "metadata", "text": ""}],
            {},
            [],
            False,
            1,
            set(),
            set(),
        )
        self.assertEqual(plan["action"], "finish")

    def test_public_web_chat_dispatches_research_and_selected_scope_stays_closed(self):
        import uuid
        from fastapi.testclient import TestClient
        from reproproof.api import create_app
        from reproproof.literature_answer import selected_sources_only

        self.assertFalse(selected_sources_only("请检索相关文献，后续实验只用 CPU"))
        self.assertTrue(selected_sources_only("只使用我上传的文献"))
        app = create_app(out=self.root, auth_required=False)
        with TestClient(
            app,
            base_url="http://localhost:8765",
            headers={"Origin": "http://localhost:8765"},
        ) as client:
            host = app.state.workbench

            def post_turn(extra):
                chat = client.post("/api/chats", json={}).json()["id"]
                r = client.post(
                    "/api/turns",
                    json=dict(
                        chat_id=chat,
                        request_id=uuid.uuid4().hex,
                        mode="agent",
                        provider="deepseek",
                        network=True,
                        question="请查找有关数值求积收敛性的论文，给出依据。",
                        sources=[],
                        cases=[],
                        max_actions=2,
                        max_experiments=0,
                        **extra,
                    ),
                )
                self.assertEqual(r.status_code, 200, r.text)
                return r.json(), chat

            with (
                patch(
                    "reproproof.conversation.decide_with_context",
                    return_value={"action": "respond", "reply": "uncharged guess"},
                ),
                patch.object(host.conversation, "kick"),
            ):
                result, chat = post_turn({})
                self.assertIn("job_id", result)
                with host.conversation.mem.db() as db:
                    import json

                    cfg = json.loads(
                        db.execute(
                            "SELECT config FROM cm_task WHERE chat=?", (chat,)
                        ).fetchone()[0]
                    )
                    self.assertTrue(cfg["network"])
                closed, _ = post_turn({"source_scope": "selected"})
                self.assertEqual(closed["action"], "clarify")
                self.assertNotIn("job_id", closed)

    def test_catalog_loop_stops_and_permissions_cannot_be_expanded(self):
        meter = Meter("deepseek", dict(model_calls=12))
        meter.call = lambda *a: dict(action="search_catalog", query="capabilities")
        with patch.object(
            loop.materials,
            "discover",
            side_effect=AssertionError("private scope escaped"),
        ):
            res = start_research(
                dict(
                    question="Which installed capability can format a table?",
                    model_profile="deepseek",
                    mode="harness",
                    corpus_mode="provided",
                    budget=meter.limit,
                ),
                self.root,
                meter=meter,
            )
        controls = res["harness"]["controls"]
        self.assertLessEqual(len(controls), 3)
        self.assertEqual(controls[-1]["consecutive_no_progress"], 2)
        self.assertFalse(res["harness"]["actions"])
        self.assertEqual(
            (res["workflow_status"], res["goal_status"]), ("report_written", "partial")
        )
        self.assertTrue(Path(res["report"]).is_file())

    def test_native_empty_evidence_review_searches_and_selected_scope_does_not(self):
        intent = {
            "intent": "evidence_review",
            "query": "numerical trials",
            "reason": "test",
            "confidence": 1,
        }
        with (
            patch("reproproof.intent.route_intent", return_value=intent),
            patch("reproproof.web_search.search_web", return_value={"results": []}),
            patch(
                "reproproof.papers.discover_papers",
                return_value=dict(papers=[], providers=[], errors=[]),
            ) as discover,
        ):
            open_run = run_agent(
                "请核对文献证据并作答",
                self.root / "open",
                provider="offline",
                network=True,
            )
            self.assertGreater(discover.call_count, 0)
            discover.reset_mock()
            selected = run_agent(
                "请核对文献证据并作答",
                self.root / "selected",
                provider="offline",
                network=True,
                source_scope="selected",
            )
        self.assertFalse(discover.called)
        self.assertNotEqual(open_run["goal_status"], "completed")
        self.assertEqual(selected["workflow_status"], "report_written")
        self.assertNotIn("联网已关闭", open_run["stop_reason"])

    def test_choice_contract_and_grading_keep_invalid_partial_and_abstention_apart(
        self,
    ):
        opts = options(QUESTION)
        decide = lambda proposal: decision(opts, proposal, {"e1": QUOTE})
        good = decide(dict(stance="answered", choice="A", source="e1", quote=QUOTE))
        rows = [
            good,
            decide(dict(stance="answered", choice="A", source="stale", quote=QUOTE)),
            decide(dict(stance="abstained", choice=None)),
            decide(dict(stance="answered", choice="Z")),
            dict(
                stance="answered", choice="A", text="Final answer: A\nFinal answer: B"
            ),
        ]
        scores = score_choices([dict(decision=r, options=opts, gold="A") for r in rows])
        self.assertEqual(set(scores["counts"].values()), {1})
        self.assertEqual(
            (scores["accuracy"], scores["coverage"], scores["precision"]), (0.2, 0.2, 1)
        )
        self.assertEqual(rows[2]["choice"], "C")

    def test_original_sentence_timestamps_and_scoped_reads(self):
        store = ChatStore(self.root / "chat.sqlite")
        mem = Memory(store)
        a, b = store.create()["id"], store.create()["id"]
        quote = "The Meridian gauge now reads 19 units after recalibration."
        text = "Unrelated background. " * 160 + quote + " Additional information."
        mid = store.append(a, "user", text)["id"]
        stranger = store.append(b, "user", "Meridian in another chat")["id"]
        rows = mem.recall(a, "What does the Meridian gauge read after recalibration?")
        self.assertIn(quote, rows[0]["text"])
        self.assertEqual(rows[0]["text"], text[rows[0]["start"] : rows[0]["end"]])
        pack = dict(
            current="What does my Meridian gauge read?",
            active=mem.state(a),
            history=[],
            recall=rows,
        )

        class Reader:
            def call(self, *args):
                return dict(
                    stance="answered",
                    answer="19 units",
                    citations=[dict(message_id=mid, quote=quote)],
                )

        msg, receipt = history_answer.answer(mem, a, pack, [mid], Reader())
        self.assertIn("19", msg)
        self.assertEqual(receipt["sources"][0]["start"], text.index(quote))
        hidden, denied = history_answer.answer(mem, a, pack, [stranger], Reader())
        self.assertEqual((denied["stance"], denied["sources"]), ("invalid", []))
        self.assertNotIn("another chat", hidden)

    def test_incomplete_read_gets_a_date_scoped_neighbor_and_preserves_the_exact_span(
        self,
    ):
        import uuid

        store = ChatStore(self.root / "neighbors.sqlite")
        chat = store.create()["id"]
        memory = Memory(store)
        topic = store.append(
            chat, "user", "What was the identifier for the Meridian field station?"
        )["id"]
        fact = "The final identifier was Cedar-47."
        neighbor = store.append(chat, "assistant", fact)["id"]
        q = "What is my prior field station identifier?"
        turn = memory.begin(chat, uuid.uuid4().hex, q, {"q": q})[0]
        pack = dict(
            current=q,
            active=memory.state(chat),
            history=[],
            recall=[{"message_id": topic}],
        )
        roles = []

        class Reader:
            def call(self, role, instruction, context, maximum):
                roles.append(role)
                if len(roles) == 1:
                    return dict(
                        stance="abstained",
                        gap="No identifier in the selected question.",
                    )
                self_ids = [r["message_id"] for r in context["passages"]]
                assert neighbor in self_ids and turn["user_id"] not in self_ids
                return dict(
                    stance="answered",
                    answer="Cedar-47",
                    citations=[dict(message_id=neighbor, quote=fact)],
                )

        reply, proof = history_answer.answer(
            memory, chat, pack, [topic], Reader(), turn["user_id"]
        )
        self.assertIn("Cedar-47", reply)
        self.assertEqual(
            (
                proof["prior_stance"],
                proof["read_rounds"],
                proof["sources"][0]["message_id"],
            ),
            ("abstained", 2, neighbor),
        )

    def test_ranking_format_repair_is_bounded_and_only_promotes_visible_documents(self):
        class Meter:
            def __init__(self):
                self.roles = []

            def call(self, role, *args):
                self.roles.append(role)
                return (
                    {"positions": [2, 1]}
                    if role.endswith("repair")
                    else {"promote": ["outside"]}
                )

        meter = Meter()
        docs = {v: dict(title=v, text="A measured result.") for v in ("x", "y")}
        ranking, _ = retrieval.rerank(
            ["x", "y"],
            docs,
            {k: v["text"] for k, v in docs.items()},
            "result",
            ["x", "y"],
            meter,
            version=2,
        )
        self.assertEqual(ranking, ["y", "x"])
        self.assertEqual(meter.roles, ["rerank", "rerank.invalid_id_repair"])

    def test_time_cutoff_applies_to_both_recent_history_and_selected_passages(self):
        import uuid

        store = ChatStore(self.root / "dates.sqlite")
        mem = Memory(store)
        chat = store.create()["id"]
        first = store.append(
            chat, "user", "My Meridian instrument originally used copper."
        )["id"]
        second = store.append(chat, "user", "My Meridian instrument now uses quartz.")[
            "id"
        ]
        with mem.db(True) as db:
            for mid, date in ((first, "2024-01-10"), (second, "2025-01-10")):
                db.execute(
                    "UPDATE messages SET created_at=? WHERE id=?",
                    (date + "T10:00:00", mid),
                )
        q = "As of 2024-06-15, what was in my Meridian instrument?"
        turn = mem.begin(chat, uuid.uuid4().hex, q, {"q": q})[0]
        pack = mem.context(chat, turn["user_id"], q)
        self.assertIn("copper", str(pack["recall"]))
        self.assertNotIn("quartz", str(pack["recall"]) + str(pack["history"]))
        self.assertIn(
            second,
            [r["message_id"] for r in mem.recall(chat, "current Meridian instrument")],
        )

    def test_provisional_title_can_only_be_a_lead_and_scalar_answer_needs_its_number(
        self,
    ):
        from reproproof.papers import acquisition_leads, screen_discovery

        data = [
            dict(
                id="x",
                title="Meridian in the mountains",
                abstract="",
                provider="crossref",
                doi="10.1234/x",
            ),
            dict(
                id="y",
                title="Average values in surveys",
                abstract="",
                provider="crossref",
                doi="10.1234/y",
            ),
        ]
        accepted, _ = screen_discovery(data, "Meridian gauge calibration stability")
        self.assertFalse(accepted)
        leads = acquisition_leads(
            data, accepted, "What is the stability of the Meridian gauge calibration?"
        )
        self.assertEqual([r["title"] for r in leads], ["Meridian in the mountains"])
        self.assertEqual(leads[0]["discovery_stage"], "provisional")
        out = decision(
            options(QUESTION),
            dict(stance="answered", choice="B", source="s", quote=QUOTE),
            {"s": QUOTE},
        )
        self.assertNotEqual(out["stance"], "answered")

    @unittest.skipUnless(retrieval.default_ranker_version() == 3, "SQLite FTS5 is unavailable")
    def test_whole_document_order_replays_without_changing_candidate_membership(self):
        corpus = [
            {"id": "a", "title": "Calibration", "text": "A calibration curve."},
            {"id": "z", "title": "Observations", "text": "Sensors measure winds and transmit readings."},
            {"id": "b", "title": "Forecast", "text": "Watersheds store rainfall."},
        ]
        query = "sensor wind"
        meter = Meter("deepseek", dict(model_calls=8, total_tokens=12000))
        def response(role, *args):
            if role == "expand":
                return {"queries": ["record field measurements"]}
            return {"promote": [], "positions": []}
        meter.call = response
        questions = [{"id": "q", "question": query}]
        rankings = {}
        for version in (2, 3):
            observed = retrieval.rank_queries(corpus, questions, meter, version=version)
            row = observed[0]
            rankings[version] = row
            protocol = {"handler": "retrieval_ablation.v1", "ranker_version": version,
                        "queries": ["q"], "documents": len(corpus)}
            replay = retrieval.evaluate_frozen(observed, {"q": ["z"]}, protocol, corpus, questions)
            self.assertEqual(replay["denominator"], 1)
        self.assertEqual(rankings[2]["candidate_ids"], rankings[3]["candidate_ids"])
        self.assertEqual(rankings[2]["V0"][0], "a")
        self.assertEqual(rankings[3]["V0"][0], "z")
        with retrieval.document_index(corpus) as db:
            self.assertEqual(retrieval.order_documents(db, "!!!", ["b", "a"]), ["b", "a"])

    @unittest.skipUnless(retrieval.default_ranker_version() == 3, "SQLite FTS5 is unavailable")
    def test_v3_replays_extended_policy_and_rejects_a_changed_protocol(self):
        corpus = [dict(id=str(i), title=f"Calibration {i}", text="Measured sensor delays " + str(i))
                  for i in range(125)]
        queries = [dict(id="q", question="sensor delay")]
        meter = Meter("deepseek", dict(model_calls=8, total_tokens=12000))

        def respond(role, instruction, context, limit):
            if role == "expand":
                return {"queries": [queries[0]["question"]]}
            return {"promote": [context["candidates"][0]["id"]]}

        meter.call = respond
        rows = retrieval.rank_queries(corpus, queries, meter, version=3, candidate_depth=112,
                                      candidate_channel="entity", visible_limit=7, snippet_chars=180, strategy="fused")
        row = rows[0]
        self.assertEqual(len(row["candidate_ids"]), 112)
        self.assertEqual((row["rerank_check"]["visible"], row["rerank_check"]["strategy"]), (7, "fused"))
        protocol = dict(handler="retrieval_ablation.v1", ranker_version=3, documents=len(corpus),
                        queries=["q"], candidate_depth=112, candidate_channel="entity")
        replay = retrieval.evaluate_frozen(rows, {"q": ["7"]}, protocol, corpus, queries)
        self.assertEqual(replay["denominator"], 1)
        with self.assertRaisesRegex(ValueError, "candidate policy"):
            retrieval.evaluate_frozen(rows, {"q": ["7"]}, {**protocol, "candidate_depth":100}, corpus, queries)
        # Early v2 callers stored optional candidate settings in the ranking row.
        old = retrieval.rank_queries(corpus, queries, meter, version=2, candidate_depth=112, candidate_channel="entity")
        legacy = {k:v for k,v in protocol.items() if k not in {"candidate_depth", "candidate_channel"}}
        legacy["ranker_version"] = 2
        self.assertEqual(retrieval.evaluate_frozen(old, {"q": ["7"]}, legacy, corpus, queries)["denominator"], 1)

    def test_fixed_memory_reread_probe_exposes_its_two_calls(self):
        from scripts.evaluate_public_evidence import RereadProbe
        probe = RereadProbe()
        case = {"passages": [{"message_id": "m1"}]}
        self.assertEqual(probe.available_calls(), 2)
        with self.assertRaises(ValueError):
            probe.call("memory.field_plan", "", {}, 40)
        for role in ("turn.explain_history", "turn.explain_history.followup"):
            self.assertEqual(probe.call(role, "", case, 40)["stance"], "abstained")
        self.assertEqual(probe.available_calls(), 0)
        with self.assertRaises(ValueError):
            probe.call("turn.explain_history.followup", "", case, 40)

    def test_deeper_candidates_preserve_baseline_head_and_unknown_promotions_fail(self):
        docs = [
            dict(id=str(i), title=f"method {i}", text="numerical model " * 3 + str(i))
            for i in range(125)
        ]
        index = retrieval.BM25(docs)
        pool, snips = retrieval.candidate_pool(index, "method 17", ["numerical model"])
        first = index.rank("method 17")[0]
        self.assertEqual(
            pool[:50], retrieval.fuse([first, index.rank("numerical model")[0]])
        )
        self.assertEqual(len(set(pool)), 100)

        class Invalid:
            def call(self, *args):
                return {"promote": ["not-in-candidates"]}

        with self.assertRaisesRegex(ValueError, "invalid_ranking"):
            retrieval.rerank(
                pool[:50], index.docs, snips, "method 17", first, Invalid(), version=2
            )
