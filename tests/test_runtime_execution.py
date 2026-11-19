import json
import os
from unittest.mock import patch

from runtime_fixture import Fixture, ROOT
import sys
from reproproof.research_runtime.process import Worker
from reproproof.research_runtime import acceptance, bundles, ledger, queries, scheduler
from reproproof.research_runtime.contracts import Fault, canonical, sha


class ExecutionTests(Fixture):
    def test_D1_A13_A17_A19_A21_A22_A32_A33_A34_A35_real_execution(self):
        rid = self.setup_run()

        # The real handlers execute out of process. Their module contract only imports
        # the registered engine/figure math; no external source or model mocks supply results.
        def guarded(work):
            return Worker(
                work, [sys.executable, str(ROOT / "tests/runtime_fault_driver.py"), "guarded", str(work)]
            )

        with patch("reproproof.planner.live_client", side_effect=AssertionError), patch(
            "socket.socket.connect", side_effect=AssertionError
        ), patch.dict(os.environ, {"RUNTIME_PRIVATE_SENTINEL": "test-only"}):
            state = scheduler.schedule(self.reg, rid, worker_factory=guarded)
        self.assertEqual(state["status"], "succeeded")
        self.assertEqual(state["liveness"], "not_probed")
        events = queries.page(self.reg, rid, 0, 100)["events"]
        launches = [e["task_id"] for e in events if e["event_type"] == "attempt_started"]
        self.assertEqual(launches, ["T1", "T2", "T3", "T4", "T5"])
        self.assertEqual([e["event_type"] for e in events][2:4], ["attempt_started"] * 2)
        running = set()
        done = set()
        deps = {"T3": {"T2"}, "T4": {"T3"}, "T5": {"T1", "T2", "T3", "T4"}}
        for e in events:
            tid = e["task_id"]
            if e["event_type"] == "attempt_started":
                self.assertTrue(deps.get(tid, set()) <= done)
                running.add(tid)
                self.assertLessEqual(len(running), 2)
            if e["event_type"] == "accepted":
                running.remove(tid)
                done.add(tid)
        self.assertEqual(queries.page(self.reg, rid, 0, 1)["next_after_seq"], 1)
        self.assertEqual(queries.page(self.reg, rid, 1, 1)["events"][0]["seq"], 2)
        self.assertTrue(all(t["attempts"][0]["status"] == "succeeded" for t in state["tasks"]))
        report = state["outputs"]["T5"]["report"]
        graph = queries.lineage(self.reg, report, 20, 500)
        self.assertTrue(
            {
                "declared_dependency",
                "plan_association",
                "runtime_input",
                "runtime_output",
                "claim_citation",
                "evidence_locator",
            }
            <= {e["type"] for e in graph["edges"]}
        )
        self.assertTrue(queries.lineage(self.reg, report, 1, 2)["truncated"])
        out = self.base / "export"
        files = queries.export(self.reg, rid, out)
        manifest = json.loads((out / "manifest.json").read_bytes())
        self.assertEqual(sha((out / "manifest.json").read_bytes()), files["manifest_sha256"])
        self.assertTrue(all(sha((out / p).read_bytes()) == h for p, h in manifest["files"].items()))
        with self.reg.db() as db:
            self.assertEqual((out / "report.md").read_bytes(), self.reg.read(db, report))
            native, member_refs = bundles.members(
                self.reg, db, state["outputs"]["T2"]["bundle"], "reproproof.engine"
            )
            self.assertIn("manifest.json", member_refs)
            self.assertIn("snapshots/input-000.csv", member_refs)
            self.assertNotEqual(native["native_id"], rid)
            envelope = json.loads(self.reg.read(db, state["outputs"]["T4"]["figure"]))
            self.assertEqual(
                set(envelope),
                set(
                    "figure_schema_version bundle_ref table_ref verification_ref native_candidate_id native_result_ref native_status native_scientific_status data_kind unit".split()
                ),
            )
            fig, m = bundles.members(self.reg, db, envelope["bundle_ref"], "reproproof.paper_figures")
            self.assertEqual(m["result.json"], envelope["native_result_ref"])
            self.assertIn("published.json", m)
        summary = json.loads((out / "summary.json").read_bytes())
        self.assertEqual((summary["row_count"], summary["value"], summary["checked_value"]), (3, 4.0, "4"))
        self.assertEqual(summary["native_status"], "supported")
        claims = json.loads((out / "claims.json").read_bytes())
        self.assertTrue({"cites", "derived_from"} == {l["relation"] for l in claims["links"]})
        self.assertTrue(
            all(
                c["attempt_id"] == state["tasks"][4]["accepted_attempt_id"]
                and c["scientific_status"] == "not_assessed"
                for c in claims["claims"]
            )
        )
        selectors = {
            x["selector"].get("pointer") for x in json.loads((out / "evidence_index.json").read_bytes())
        }
        self.assertTrue(
            {
                "/row_count",
                "/value",
                "/claim/expected",
                "/claim/absolute_tolerance",
                "/status",
                "/scientific_status",
                "/replay_result/metrics/checked_value",
            }
            <= selectors
        )
        view = (out / "report-view.md").read_text(encoding="utf-8")
        from pypdf import PdfReader
        from PIL import Image
        import xml.etree.ElementTree as ET

        self.assertEqual(len(PdfReader(out / "T4-figure.pdf").pages), 1)
        with Image.open(out / "T4-figure.png") as image:
            image.verify()
        self.assertTrue(ET.parse(out / "T4-figure.svg").getroot().tag.endswith("svg"))
        self.assertIn("](T4-figure.pdf)", view)
        with self.assertRaises(Fault):
            queries.export(self.reg, rid, out)

    def test_A18_tampered_mean_rejected_independent_branch_continues(self):
        rid = self.setup_run()
        real = bundles.collect

        def tamper(folder, names=None):
            files = real(folder, names)
            if "observation.json" in files:
                obs = json.loads(files["observation.json"])
                obs["value"] = 999
                files["observation.json"] = canonical(obs)
                # Coherent outer hashes still cannot turn disagreement into a scientific mismatch.
                receipt = json.loads(files["receipt.json"])
                receipt["observation_sha256"] = sha(files["observation.json"])
                files["receipt.json"] = canonical(receipt)
                manifest = json.loads(files["manifest.json"])
                manifest["sha256"] = {k: sha(v) for k, v in files.items() if k != "manifest.json"}
                files["manifest.json"] = canonical(manifest)
            return files

        with patch.object(bundles, "collect", tamper):
            state = scheduler.schedule(self.reg, rid)
        self.assertEqual(
            [t["status"] for t in state["tasks"]], ["succeeded", "failed", "blocked", "blocked", "blocked"]
        )
        self.assertEqual(state["tasks"][1]["error"], "NATIVE_VALIDATION_FAILED")
        self.assertEqual(state["tasks"][1]["attempt_count"], 1)

    def test_A20_bundle_member_names_bounds_and_adapter_gate(self):
        for names in [
            ["../x"],
            ["/x"],
            ["a//b"],
            ["a\\b"],
            ["C:x"],
            ["NUL.txt"],
            ["x."],
            ["x", "X"],
            ["a/file", "A/file2"],
            ["a/b", "a"],
            ["a", "a/b"],
            ["x", "x"],
            ["./x"],
            ["x\x00"],
        ]:
            with self.subTest(names=names), self.assertRaises(Fault):
                bundles.validate_names(names)
        directory = self.base / "too-many"
        directory.mkdir()
        for i in range(65):
            (directory / str(i)).touch()
        self.fault("SOURCE_TOO_LARGE", bundles.collect, directory)
        from reproproof.research_runtime.native import execute

        wd = self.base / "worker"
        (wd / "rebuild").mkdir(parents=True)
        bad = {"adapter": "ode", "mode": "execute", "parameters": {"operation": "mean"}}
        (wd / "rebuild/protocol.json").write_bytes(canonical(bad))
        with patch("reproproof.engine.replay", side_effect=AssertionError):
            self.fault(
                "NATIVE_VALIDATION_FAILED",
                execute,
                wd,
                dict(handler="replay_table.v1", refs={}, parameters={}, protocol=bad),
            )

    def test_A21_unpublished_or_wrong_candidate_rejected(self):
        folder = self.base / "figure"
        folder.mkdir()
        (folder / "published.json").write_bytes(canonical({"candidate": str(self.base / "elsewhere")}))
        with self.assertRaises(Fault):
            bundles.figure_files(folder, "invalid")

    def test_A21_partial_figure_never_publishes_a_formal_figure_port(self):
        rid = self.setup_run({"T2", "T3", "T4"})
        original = bundles.collect

        def incomplete(folder, names=None):
            files = original(folder, names)
            if "published.json" in files:
                result = json.loads(files["result.json"])
                result["status"] = "review_pending"
                files["result.json"] = canonical(result)
            return files

        with patch.object(bundles, "collect", incomplete):
            state = scheduler.schedule(self.reg, rid)
        self.assertEqual(state["status"], "failed")
        self.assertEqual(state["outputs"]["T4"], {})
        self.assertEqual(state["tasks"][-1]["attempt_count"], 1)
        dest = self.base / "partial"
        queries.export(self.reg, rid, dest)
        manifest = json.loads((dest / "manifest.json").read_bytes())
        self.assertFalse(manifest["complete"])
        self.assertEqual(manifest["status"], "failed")
        self.assertFalse(list(dest.glob("*.png")))

    def test_A22_wrong_worker_number_prevents_any_report_claim_or_output(self):
        rid = self.setup_run()
        real = acceptance.validate_result

        def injected(reg, db, r, t, refs, work, proposal):
            if t["handler"] == "render_report.v1":
                proposal = {**proposal, "value": 400}
            return real(reg, db, r, t, refs, work, proposal)

        with patch.object(acceptance, "validate_result", injected):
            s = scheduler.schedule(self.reg, rid)
        self.assertEqual(s["status"], "failed")
        self.assertEqual(s["outputs"]["T5"], {})
        with self.reg.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM claims").fetchone()[0], 0)

    def test_A31_corrupt_input_and_accepted_member_block_resume(self):
        rid = self.setup_run({"T2"})
        with self.reg.db() as db:
            p = self.reg.path(self.reg.record(db, self.table))
        original = p.read_bytes()
        p.write_bytes(b"modified")
        with self.assertRaisesRegex(Fault, self.table):
            scheduler.schedule(self.reg, rid)
        p.write_bytes(original)
        state = scheduler.schedule(self.reg, rid)
        with self.reg.db() as db:
            _, members = bundles.members(self.reg, db, state["outputs"]["T2"]["bundle"], "reproproof.engine")
            ref = members["trace.json"]
            self.reg.path(self.reg.record(db, ref)).unlink()
        with self.assertRaisesRegex(Fault, ref):
            scheduler.schedule(self.reg, rid, resume=True)
        self.assertEqual(state, ledger.status(self.reg, rid))
        out = self.base / "not-created"
        with self.assertRaises(Fault):
            queries.export(self.reg, rid, out)
        self.assertFalse(out.exists())

    def test_A33_cli_query_codes_listing_and_non_disclosure(self):
        from types import SimpleNamespace
        from reproproof.research_runtime.cli import execute

        with patch(
            "reproproof.research_runtime.store.Registry", side_effect=PermissionError("private-path-sentinel")
        ):
            with self.assertRaises(Fault) as error:
                execute(
                    SimpleNamespace(command="artifact-list", registry=self.reg.root, project_id=self.project)
                )
        self.assertEqual(str(error.exception), "STORAGE_ERROR")
        path, b = self.setup_run({"T2"}, create=False)
        one = ledger.create(self.reg, path, "first")
        two = ledger.create(self.reg, path, "second")
        first = self.cli("workflow-list", "--limit", 1)
        self.assertEqual(first["runs"][0]["run_id"], two["run_id"])
        later = self.cli("workflow-list", "--before-seq", first["next_before_seq"])
        self.assertEqual(later["runs"][0]["run_id"], one["run_id"])
        self.assertEqual(self.cli("workflow-events", "--run-id", one["run_id"])["events"][0]["seq"], 1)
        self.cli("workflow-list", "--limit", 0, expected=2)
        spec = self.src / "selector"
        spec.write_bytes(
            canonical(
                dict(
                    evidence_schema_version=1,
                    artifact_ref=self.text,
                    selector={"type": "text_span", "char_start": 0, "char_end": 4},
                    selected_value="private-sentinel",
                )
            )
        )
        msg = self.cli("evidence-register", "--spec", spec, expected=2)
        self.assertNotIn("private-sentinel", msg)
        with self.reg.db() as db:
            self.reg.path(self.reg.record(db, self.text)).unlink()
        r = self.cli("artifact-check", "--ref", self.text, expected=1)
        self.assertFalse(r["integrity_ok"])
