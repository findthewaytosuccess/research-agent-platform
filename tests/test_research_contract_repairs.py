"""Regression probes for the research contracts, using actual inputs, tools and ledgers."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.conversation_protocol import (
    compile_conditions,
    resolved_settings,
    retained_clauses,
)
from reproproof.harness import experiment
from reproproof.harness.provenance import bind_measurements
from reproproof.harness.runtime import replay
from reproproof.openalex_content import formats, parse_tei
from reproproof.harness.claims import assess_claims


class ContractTests(unittest.TestCase):
    def test_chinese_fraction_reaches_real_indices_and_independent_replay(self):
        rows = [dict(t=i, y=i) for i in range(90)]
        raw = ("t,y\n" + "".join(f"{i},{i}\n" for i in range(90))).encode()
        for words in ("前70%", "前七成", "前百分之七十"):
            state = dict(
                version=7,
                items=[
                    dict(
                        kind="constraint",
                        body=words + "数据用于训练",
                        source="U1",
                        born=3,
                    )
                ],
            )
            cond = compile_conditions(state, "主指标改为均方根误差")
            frac, metric = resolved_settings(cond)
            args = dict(time_column="t", value_column="y", train_fraction=frac)
            _, cut = experiment.split(rows, args)
            self.assertEqual((cut, metric), (63, "RMSE"))
            self.assertEqual(
                cond["fields"]["train_fraction"]["sources"][0]["source_turn_id"], "U1"
            )
            forecasts = [
                dict(index=i, prediction=dict(last=i - 1)) for i in range(cut, 90)
            ]
            self.assertEqual(
                replay(raw, args, forecasts)["last"], dict(n=27, MAE=1, RMSE=1)
            )

    def test_split_role_stays_with_its_ratio(self):
        for clause in ("前七成训练，后30%的数据用于测试", "训练集占0.7", "训练比例为0.70",
                       "测试集占0.3", "七成用作训练集，三成留作测试集"):
            with self.subTest(clause=clause):
                self.assertEqual(resolved_settings(compile_conditions({}, clause))[0], 0.7)
        for clause in ("训练后误差下降了20%", "误差排名前10%"):
            with self.subTest(clause=clause):
                field = compile_conditions({}, clause)["fields"]["train_fraction"]
                self.assertEqual(field["parse_status"], "unspecified")
        for clause in ("前七成用于测试", "后30%的数据用于训练"):
            with self.subTest(clause=clause), self.assertRaises(ValueError):
                resolved_settings(compile_conditions({}, clause))

    def test_unspecified_excluded_unknown_conflict_and_metric_role(self):
        for phrase in (
            "主指标改为平均绝对百分比误差",
            "不要 MAE",
            "随机七成用于训练",
            "前70%用于训练，前75%用于训练",
            "将早停指标改为 RMSE",
            "训练比例由你猜",
        ):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                resolved_settings(compile_conditions({}, phrase))
        self.assertEqual(
            resolved_settings(compile_conditions({}, "不要 MAE，改用 RMSE")),
            (0.8, "RMSE"),
        )
        self.assertEqual(
            retained_clauses("前七成用于训练，主指标使用MAE", "主指标改为均方根误差"),
            ["前七成用于训练"],
        )

    def test_schema_wrappers_never_weaken_provenance(self):
        array = dict(type="array", items=dict(type="integer"))
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "step-01").mkdir()
            (root / "step-01/observation.json").write_text(
                json.dumps(
                    dict(
                        selected=[dict(x="9007199254740993"), dict(x="3")],
                        row_ids=[2, 3],
                    )
                )
            )
            records = [
                dict(
                    tool="table.inspect",
                    step=1,
                    folder="step-01",
                    ref="table@v2",
                    status="observed",
                )
            ]
            link = dict(artifact_ref="table@v2", column="x")
            for wrap in (
                array,
                {"oneOf": [{"type": "null"}, array]},
                {"allOf": [array]},
                {"anyOf": [array, {"type": "null"}]},
                {"$ref": "#/$defs/column"},
            ):
                schema = {
                    "$defs": {"column": array},
                    "properties": {"nested": {"properties": {"x": wrap}}},
                }

                def bind(v):
                    return bind_measurements(
                        schema, dict(nested=dict(x=v)), root, records
                    )[0]["nested"]["x"]

                self.assertEqual(bind(link), [9007199254740993, 3])
                for bad in (
                    [999],
                    dict(link, values=[999]),
                    dict(link, artifact_ref="table@v1"),
                    dict(link, row_ids=[3, 2]),
                    dict(link, column="other"),
                ):
                    with self.assertRaises(ValueError):
                        bind(bad)
            sc = {
                "properties": {
                    "x": {"type": "number", "x-reproproof-role": "artifact_scalar"},
                    "mean": {"type": "number", "x-reproproof-role": "derived_artifact"},
                    "seed": {"type": "integer", "x-reproproof-role": "config_literal"},
                }
            }
            bound, receipt = bind_measurements(
                sc,
                dict(
                    x=dict(link, row_ids=[3]),
                    mean=dict(link, operation="mean"),
                    seed=55,
                ),
                root,
                records,
            )
            self.assertEqual(bound, dict(x=3, mean=4503599627370498, seed=55))
            self.assertEqual(receipt["mean"]["operation"], "mean")

    def test_declared_pairs_align_rows_and_nullable_is_legal(self):
        field = {
            "type": ["array", "null"],
            "items": {"type": "number"},
            "x-reproproof-pair": "test",
        }
        schema = {"properties": {"x": field, "y": field}}
        self.assertEqual(
            bind_measurements(schema, dict(x=None, y=None), None, [])[0],
            dict(x=None, y=None),
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "observation.json").write_text(
                '{"selected":[{"v":"3"},{"v":"4"}],"row_ids":[8,9]}'
            )
            rec = dict(
                tool="table.inspect", step=1, ref="ref", status="observed", folder="."
            )
            with self.assertRaisesRegex(ValueError, "different row IDs"):
                bind_measurements(
                    schema,
                    dict(
                        x=dict(from_step=1, column="v", row_ids=[8]),
                        y=dict(from_step=1, column="v", row_ids=[9]),
                    ),
                    path,
                    [rec],
                )

    def test_known_and_unknown_pi_usage_without_double_charge(self):
        from reproproof.chat_store import ChatStore
        from reproproof.conversation_store import Memory
        from reproproof.conversation_budget import Quota
        from reproproof.analyst.model import BudgetError

        with TemporaryDirectory() as tmp:
            store = ChatStore(Path(tmp) / "chats.sqlite")
            mem = Memory(store)
            with mem.db(True) as db:
                db.execute(
                    "CREATE TABLE cm_reserve(chat,owner,cap,tokens,PRIMARY KEY(chat,owner))"
                )
            q = Quota(mem, "chat", "run", 6, 1000)
            self.assertEqual(q.external_allocation("P", 2, 400), (2, 400))
            q.external_receipt("P", "P/1", 60)
            q.external_receipt("P", "P/1", 60)
            with q.ticket(550) as charge:
                with self.assertRaises(BudgetError):
                    with q.ticket(120):
                        pass
                charge.update(sent=True, tokens=30)
            q.external_receipt("P", "P/2", None)
            q.release_external("P")
            with mem.db() as db:
                self.assertEqual(q.totals(db), (3, 430))
            self.assertEqual(q.available_tokens(), 570)
            self.assertEqual(
                mem.budget_view("chat", 6, 1000, 16000)["unknown_reserved_tokens"], 340
            )
            q.external_allocation("crashed", 1, 200)
            with patch("reproproof.conversation_recovery.alive", return_value=False):
                self.assertEqual(q.available_tokens(), 370)
                self.assertEqual(q.available_tokens(), 370)

    def test_two_revisions_reuse_predictions_but_recompute_scores(self):
        from reproproof.analyst.service import start_research, continue_research
        from reproproof.analyst.model import Meter
        from reproproof.harness.catalog import Catalog

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            csv = root / "series.csv"
            csv.write_text("t,y\n" + "".join(f"{i},{i * i}\n" for i in range(40)))
            dataset = Catalog(root).dataset(csv)
            meter = Meter("local", {})
            semantic_probes = []

            def decide(role, task, ctx, cap):
                if role == "next_action":
                    return dict(action="use", id="numeric.forecast")
                if role == "bind_arguments":
                    return dict(
                        arguments=dict(
                            time_column="t",
                            value_column="y",
                            expressions={"last": "history[-1]"},
                        )
                    )
                if role == "protocol_conformance":
                    semantic_probes.append(1)
                    return dict(expected={"last": ctx["history"][-1]})
                if role == "verify_conclusion":
                    return dict(complete=True, answer="已核对")
                raise AssertionError(role)

            meter.call = decide
            items = [
                dict(kind="constraint", body="前七成用于训练"),
                dict(kind="decision", body="主指标 MAE"),
            ]
            first = start_research(
                dict(
                    question="按年度做持续值预测",
                    mode="harness",
                    corpus_mode="provided",
                    model_profile="local",
                    conversation_state=dict(items=items, state_version=1),
                    harness=dict(dataset=dataset, tools=["numeric.forecast"]),
                ),
                root,
                meter=meter,
            )
            items = [items[0], dict(kind="decision", body="主指标 RMSE")]
            second = continue_research(
                root,
                first["session_id"],
                "仅修改报告指标为 RMSE，保留其他条件",
                meter=meter,
                conversation_state=dict(items=items, state_version=2),
            )
            self.assertEqual(
                (first["status"], second["status"]), ("completed", "completed")
            )
            self.assertEqual(semantic_probes, [1])

            def obs(st):
                p = Path(st["report"]).parent
                return json.loads(
                    next(p.glob("experiment/step-*/observation.json")).read_bytes()
                )

            a, b = obs(first), obs(second)
            self.assertEqual(
                (a["metric"], b["metric"], b["history_rows"]), ("MAE", "RMSE", 28)
            )
            self.assertEqual(b["impact"]["source_revision"], first["revision"])
            self.assertEqual(a["metrics"], b["metrics"])
            self.assertNotEqual(
                a["verification"]["run_id"], b["verification"]["run_id"]
            )

    def test_normal_mcp_entry_dispatches_registered_values(self):
        import shutil
        from reproproof.analyst.service import start_research
        from reproproof.analyst.model import Meter
        from reproproof.harness.catalog import BASE, Catalog

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(
                BASE / "mcp.servers.example.json", root / "mcp.servers.json"
            )
            table = root / "samples.csv"
            table.write_text("x\n8\n11\n13\n")
            csv_id = Catalog(root).dataset(table, True)
            meter = Meter("local", {})
            tool = "mcp.research-demo.mean"
            actions = iter(["table.inspect", tool, None])

            def decide(role, task, ctx, cap):
                if role == "next_action":
                    choice = next(actions)
                    return (
                        dict(action="use", id=choice)
                        if choice
                        else dict(action="finish")
                    )
                if role == "bind_arguments":
                    args = (
                        dict(columns=["x"], end="last", count=2)
                        if ctx["tool"]["id"] == "table.inspect"
                        else dict(values=dict(from_step=1, column="x"))
                    )
                    return dict(arguments=args)
                return dict(complete=True, answer="12")

            meter.call = decide
            st = start_research(
                dict(
                    question="用 MCP 核对末两行的均值",
                    mode="harness",
                    corpus_mode="provided",
                    model_profile="local",
                    harness=dict(dataset=csv_id, servers=["research-demo"]),
                ),
                root,
                meter=meter,
            )
            self.assertEqual(st["status"], "completed", st["errors"])
            folder = Path(st["report"]).parent / "experiment/step-02"
            protocol = json.loads((folder / "protocol.json").read_bytes())
            self.assertEqual(protocol["arguments"], {"values": [11, 13]})
            self.assertEqual(protocol["source_bindings"]["values"]["row_ids"], [1, 2])
            reply = json.loads((folder / "mcp-receipt.json").read_bytes())
            self.assertEqual(reply["structuredContent"]["mean"], 12)

    def test_api_only_server_removes_local_endpoints_and_bypasses_embedding_weights(
        self,
    ):
        import os
        import sys
        import start
        from reproproof.planner import _live_client, PlanError
        from reproproof.rag import RagStore

        observed = []

        def check_server(root, out, port):
            self.assertNotIn("LOCAL_MODEL_NAME", os.environ)
            self.assertNotIn("LOCAL_VISION_MODEL_NAME", os.environ)
            with self.assertRaises(PlanError):
                _live_client("local")
            with (
                TemporaryDirectory() as tmp,
                RagStore(Path(tmp) / "rag.sqlite", embedding="fastembed") as rag,
            ):
                observed.append(rag.retrieval_mode)

        with (
            patch.dict(
                os.environ,
                {"LOCAL_MODEL_NAME": "unused", "LOCAL_VISION_MODEL_NAME": "unused"},
            ),
            patch("reproproof.web.serve", side_effect=check_server),
        ):
            for command in ("serve", "serve-auth"):
                with self.subTest(command=command), patch.object(sys, "argv", ["start.py", command, "--no-local-models"]):
                    self.assertEqual(start.main(), 0)
        self.assertEqual(observed, ["lexical_bm25", "lexical_bm25"])

    def test_unknown_transport_usage_and_local_native_json(self):
        import io
        from reproproof.context_assembler import usage_cost
        from reproproof.planner import _live_client

        self.assertEqual(usage_cost({}, 90, None, 120), (210, "unknown"))
        seen = []

        class Opener:
            def open(self, req, timeout):
                seen.append((req.full_url, json.loads(req.data)))
                return io.BytesIO(
                    json.dumps(
                        dict(
                            message={"content": '{"answer":"ok"}'},
                            done=True,
                            done_reason="stop",
                            prompt_eval_count=23,
                            eval_count=7,
                        )
                    ).encode()
                )

        with (
            patch.dict(
                "os.environ",
                {
                    "LOCAL_BASE_URL": "http://127.0.0.1:11434/v1",
                    "LOCAL_MODEL_NAME": "test",
                    "REPROPROOF_LOCAL_BACKEND": "ollama",
                },
            ),
            patch("urllib.request.build_opener", return_value=Opener()),
        ):
            _, call = _live_client("local", max_tokens=256, thinking=False)
            self.assertEqual(
                call([{"role": "user", "content": "JSON"}]), {"answer": "ok"}
            )
            self.assertEqual(call.calls[-1]["usage"]["total_tokens"], 30)
        url, payload = seen[0]
        self.assertEqual(url, "http://127.0.0.1:11434/api/chat")
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["options"]["num_predict"], 256)

    def test_tei_identifies_body_and_structured_table(self):
        paper = dict(
            id="https://openalex.org/W100",
            title="Measured seasonal response at three stations",
            doi="10.1234/abcd",
            has_content={"grobid_xml": True},
            abstract="Summary",
        )
        raw = (
            """<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader><fileDesc><titleStmt><title>Measured seasonal response at three stations</title>
            </titleStmt><sourceDesc><idno type="DOI">10.1234/abcd</idno></sourceDesc></fileDesc></teiHeader><text><body>
            <div><head>Results</head><p>Seasonal observations were compared using fixed sampling times at each station.
            All measurements were collected using the same interval and temperature probe.</p><table><row><cell>Station</cell>
            <cell>Response (K)</cell></row><row><cell>A</cell><cell>4</cell></row></table></div></body></text></TEI>"""
        ).encode()
        with TemporaryDirectory() as tmp:
            url = formats(paper)["grobid-xml"]
            result = parse_tei(paper, Path(tmp), url, raw)
            self.assertEqual(result["available_tables"][0][1], ["A", "4"])
            self.assertEqual(result["table_quality"], "extracted_unverified")
            with self.assertRaises(ValueError):
                parse_tei(dict(paper, doi="10.1234/different"), Path(tmp), url, raw)
            from reproproof.paper_access import acquire_paper
            from reproproof.library import LiteratureLibrary

            def legacy(subject, dest):
                return dict(
                    subject, text="Summary", access_level="abstract", requests=0
                )

            subject = {
                **paper,
                "public": True,
                "provider": "openalex",
                "openalex_id": paper["id"],
            }
            with (
                patch(
                    "reproproof.scholarly_sources.lookup_open_access",
                    return_value=dict(locations=[], attempts=[]),
                ),
                patch.dict("os.environ", {"OPENALEX_API_KEY": "test"}),
                patch("reproproof.openalex_content.download", return_value=raw),
            ):
                acquired = acquire_paper(
                    subject, Path(tmp) / "fetch", legacy_fetch=legacy
                )
            self.assertEqual(acquired["acquisition"]["route"], "openalex_content")
            lib = LiteratureLibrary(Path(tmp) / "lib.sqlite")
            stored = lib.get(lib.ingest([acquired])["paper_ids"][0])
            self.assertEqual(stored["available_tables"][0][1], ["A", "4"])

    def test_mismatched_or_missing_semantic_support_stays_visible(self):
        quotes = [dict(evidence="E1", quotation="Only measured at station A.")]
        claims = [
            dict(
                text="Also holds at station B.",
                conditions="B",
                evidence_refs=["E1"],
                support_status="partial",
            ),
            dict(
                text="Universal.",
                conditions="all",
                evidence_refs=["unregistered"],
                support_status="supported",
            ),
        ]
        result = assess_claims(claims, quotes)
        self.assertEqual(
            [v["support_status"] for v in result], ["partial", "insufficient"]
        )
        self.assertEqual(result[0]["sources"], quotes)
