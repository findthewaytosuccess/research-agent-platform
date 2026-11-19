import copy
import json
import sqlite3
from contextlib import closing
from unittest.mock import patch

from runtime_fixture import Fixture, fixture_plan, receipt
from reproproof.rag import RagStore
from reproproof.research_runtime import bindings, evidence, ledger
from reproproof.research_runtime.contracts import Fault, canonical, sha
from reproproof.research_runtime.scheduler import schedule


class BindingTests(Fixture):
    def test_A14_A15_preflight_rejects_before_creation(self):
        path, b = self.setup_run(create=False)
        variants = []
        for idx, field, value in [
            (0, "handler", "module.run"),
            (2, "handler", "render_report.v1"),
            (
                3,
                "inputs",
                {
                    "table": {"artifact_ref": self.text},
                    "verification": {"task_id": "T3", "slot": "verification"},
                },
            ),
            (4, "inputs", {"command": "shell"}),
        ]:
            c = copy.deepcopy(b)
            c["bindings"][idx][field] = value
            variants.append(c)
        c = copy.deepcopy(b)
        c["bindings"][3]["parameters"]["y_unit"] = "s"
        variants.append(c)
        c = copy.deepcopy(b)
        c["bindings"][4]["inputs"]["verification"]["slot"] = "receipt"
        variants.append(c)
        c = copy.deepcopy(b)
        c["limits"]["max_attempts"] = True
        variants.append(c)
        c = copy.deepcopy(b)
        c["bindings"][1]["parameters"]["expected"] = False
        variants.append(c)
        c = copy.deepcopy(b)
        c["bindings"][1]["parameters"]["code"] = "unknown"
        variants.append(c)
        c = copy.deepcopy(b)
        c["bindings"].pop()
        variants.append(c)
        c = copy.deepcopy(b)
        c["bindings"][2]["task_id"] = "T1"
        variants.append(c)
        c = copy.deepcopy(b)
        c["question_resolutions"] = [dict(question_index=0, answer="a")]
        variants.append(c)
        c = copy.deepcopy(b)
        c["project_id"] = "other"
        variants.append(c)
        for i, v in enumerate(variants):
            with self.subTest(case=i), self.reg.db(True) as db, self.assertRaises(Fault):
                bindings.validate(self.reg, db, v)
        p = fixture_plan()
        p["tasks"][4]["depends_on"] = ["T4"]
        planpath = self.src / "p"
        planpath.write_bytes(canonical(p))
        b["plan_ref"] = self.reg.register(planpath)["record"]["ref"]
        path.write_bytes(canonical(b))
        self.fault("INVALID_BINDING", ledger.create, self.reg, path, "bad")
        with self.reg.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
            self.assertFalse(db.execute("SELECT 1 FROM artifacts WHERE key LIKE 'binding:%'").fetchone())

    def test_A15_clarification_and_question_resolution(self):
        path, b = self.setup_run(create=False)
        planpath = self.src / "p"
        p = fixture_plan()
        p["open_questions"] = ["units?"]
        planpath.write_bytes(canonical(p))
        b["plan_ref"] = self.reg.register(planpath)["record"]["ref"]
        path.write_bytes(canonical(b))
        self.fault("UNRESOLVED_QUESTION", ledger.create, self.reg, path, "test")
        b["question_resolutions"] = [dict(question_index=0, answer="index")]
        path.write_bytes(canonical(b))
        self.assertTrue(ledger.create(self.reg, path, "resolved")["created"])
        p = fixture_plan()
        p["tasks"] = p["tasks"][:1]
        p["tasks"][0]["kind"] = "clarify_requirements"
        p.update(open_questions=["what?"], status="needs_clarification", topological_order=["T1"])
        planpath.write_bytes(canonical(p))
        b["plan_ref"] = self.reg.register(planpath)["record"]["ref"]
        path.write_bytes(canonical(b))
        self.fault("UNRESOLVED_QUESTION", ledger.create, self.reg, path, "clarify")

    def test_A16_A23_queued_freeze_idempotence_and_fingerprint(self):
        path, b = self.setup_run(ids={"T2"}, create=False)
        first = ledger.create(self.reg, path, "key")
        self.assertEqual(first["status"], "queued")
        self.assertFalse(ledger.create(self.reg, path, "key")["created"])
        path.write_bytes(canonical(b) + b" ")
        self.fault("REQUEST_CONFLICT", ledger.create, self.reg, path, "key")
        rid = first["run_id"]
        with patch("reproproof.research_runtime.ledger.fingerprint", return_value=({}, "changed")):
            self.fault("ENVIRONMENT_CHANGED", schedule, self.reg, rid)
        with self.reg.db() as db:
            r = ledger.run(db, rid)
            self.assertIsNone(r["authorization"])
            self.assertEqual(ledger.tasks(db, rid)[0]["attempt_count"], 0)
            self.assertEqual(sha(self.reg.read(db, r["binding_ref"])), r["binding_sha"])
        result = schedule(self.reg, rid)
        self.assertEqual(result["status"], "succeeded")
        with self.reg.db() as db:
            r = ledger.run(db, rid)
            self.assertEqual(r["authorization"]["entry"], "cli_explicit")
            self.assertEqual(r["authorization"]["handlers"], ["table_mean.v1"])

    def test_A14_csv_validation(self):
        for data in (
            b"x,x\n1,2",
            b"x,\n1,2",
            b"x,y\n1,nan",
            b"x,y\n1,",
            b"x,y\n1,inf",
            b"x,y\n1,1\n1.0,2",
            b"x,y\n1,2,3",
            b"\xff",
            b"x,y\n",
        ):
            with self.subTest(data=data), self.assertRaises(Fault):
                bindings.csv_values(data, ["x", "y"], True)

    def test_A15_different_artifact_even_with_identical_csv_is_not_the_verified_table(self):
        path, binding = self.setup_run(create=False)
        second = self.reg.register(self.csv, "second-table")["record"]["ref"]
        binding["bindings"][3]["inputs"]["table"]["artifact_ref"] = second
        path.write_bytes(canonical(binding))
        self.fault("INVALID_BINDING", ledger.create, self.reg, path, "wrong-source")

    def test_D3_queued_run_uses_frozen_bytes_and_exact_ref_after_deletion(self):
        rid = self.setup_run({"T2"})
        self.csv.write_bytes(b"sample,value\n1,2\n2,4\n3,12\n")
        updated = self.reg.register(self.csv, "table")["record"]
        self.assertEqual(updated["version"], 2)
        self.csv.unlink()
        state = schedule(self.reg, rid)
        with self.reg.db() as db:
            self.assertEqual(
                json.loads(self.reg.read(db, state["outputs"]["T2"]["observation"]))["value"], 4.0
            )
        self.assertEqual(state["tasks"][0]["attempts"][0]["inputs"]["table"], self.table)

    def test_D7_A11_A12_rag_historical_transaction(self):
        src = self.src / "rag.sqlite"
        with RagStore(src, embedding="lexical") as store:
            store.ingest(
                [
                    dict(
                        id=k, title=k, text="A shared original abstract measurement.", access_level="abstract"
                    )
                    for k in ("doc1", "doc2")
                ]
            )
        with closing(sqlite3.connect(src)) as db:
            v, c = db.execute(
                "SELECT v.version_id,vc.chunk_id FROM versions v JOIN version_chunks vc USING(version_id) WHERE v.document_id='doc1'"
            ).fetchone()
            self.assertEqual(db.execute("SELECT count(*) FROM chunks").fetchone()[0], 1)
        keeper = sqlite3.connect(src)
        self.addCleanup(keeper.close)
        keeper.execute("SELECT count(*) FROM versions").fetchone()
        first = evidence.import_rag(self.reg, src, "store", "doc1", v, c)["evidence"]
        with RagStore(src, embedding="lexical") as store:
            store.ingest(
                [
                    dict(
                        id="doc1",
                        title="doc1",
                        text="A new edition of a public text.",
                        access_level="fulltext",
                    )
                ]
            )
        with closing(sqlite3.connect(src)) as db:
            before = list(db.iterdump())
        args = (self.reg, src, "store", "doc1", v, c)
        with patch.object(RagStore, "__init__", side_effect=AssertionError), patch.object(
            RagStore, "search", side_effect=AssertionError
        ):
            e = evidence.import_rag(*args)["evidence"]
            self.assertEqual(e, first)
            self.fault(
                "EVIDENCE_LOCATION_MISMATCH", evidence.import_rag, self.reg, src, "store", "doc2", v, c
            )
            self.assertFalse(evidence.import_rag(*args)["created"])
        with closing(sqlite3.connect(src)) as db:
            self.assertEqual(list(db.iterdump()), before)
            db.execute("UPDATE chunks SET char_end=1 WHERE chunk_id=?", (c,))
            db.commit()
        self.fault("EVIDENCE_LOCATION_MISMATCH", evidence.import_rag, *args)
        with closing(sqlite3.connect(src)) as db:
            db.execute("UPDATE versions SET content_sha256='bad' WHERE version_id=?", (v,))
            db.commit()
        self.fault("EVIDENCE_LOCATION_MISMATCH", evidence.import_rag, *args)
        with self.reg.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 1)
            self.assertEqual(
                len(db.execute("SELECT ref FROM artifacts WHERE key LIKE 'rag:%'").fetchall()), 1
            )
        keeper.close()
        src.unlink()
        with self.reg.db() as db:
            self.assertTrue(evidence.check(self.reg, db, e["evidence_id"])["locator_ok"])
            self.assertEqual(e["native_origin"]["access_level"], "abstract")
        receipt(
            "D7",
            imported=first,
            after_version_update=e,
            original_store_offline=True,
            old_database_unchanged=True,
        )

    def test_A12_rag_failed_second_half_rolls_back(self):
        path = self.src / "rag.sqlite"
        with RagStore(path, embedding="lexical") as store:
            store.ingest(
                [dict(id="x", title="Example", access_level="fulltext", text="Some synthetic data.")]
            )
        with closing(sqlite3.connect(path)) as db:
            v, c = db.execute("SELECT version_id,chunk_id FROM version_chunks").fetchone()
        keeper = sqlite3.connect(path)
        self.addCleanup(keeper.close)
        keeper.execute("SELECT count(*) FROM versions").fetchone()
        with patch.object(evidence, "register", side_effect=Fault("STORAGE_ERROR")):
            self.fault("STORAGE_ERROR", evidence.import_rag, self.reg, path, "store", "x", v, c)
        with self.reg.db() as db:
            self.assertFalse(db.execute("SELECT ref FROM artifacts WHERE key LIKE 'rag:%'").fetchone())
