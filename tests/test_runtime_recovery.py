"""Real process death, fencing, persisted attempt limits and owned renderer teardown."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from runtime_fixture import Fixture, ROOT, receipt
from reproproof.research_runtime import ledger, scheduler
from reproproof.research_runtime.process import Worker

DRIVER = Path(__file__).with_name("runtime_fault_driver.py")


def alive(pid):
    if os.name == "nt":
        import ctypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        handle = k.OpenProcess(0x100000, False, pid)
        if not handle:
            return False
        try:
            return k.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 258
        finally:
            k.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not stat.exists() or stat.read_text().split(") ")[-1][0] != "Z"


class RecoveryTests(Fixture):
    def spawn(self, rid, mode):
        proc = subprocess.Popen(
            [sys.executable, str(DRIVER), mode, str(self.reg.root), rid, str(self.base)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        def cleanup():
            if proc.poll() is None:
                (self.base / "exit").touch()
                ledger.cancel(self.reg, rid)
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            proc.stdout.close()
            proc.stderr.close()

        self.addCleanup(cleanup)
        return proc

    def await_path(self, pattern, proc, timeout=35):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            matches = list(self.base.glob(pattern))
            if matches and matches[0].stat().st_size:
                return matches[0]
            if proc.poll() is not None:
                self.fail(str(proc.communicate())[-1400:])
            time.sleep(0.04)
        self.fail("Missing test synchronization point: " + pattern)

    def crash(self, mode, full=False, max_attempts=2):
        rid = self.setup_run(
            None if full else {"T2"}, lambda b: b["limits"].update(max_attempts=max_attempts)
        )
        proc = self.spawn(rid, mode)
        info = json.loads(self.await_path("boundary", proc).read_text())
        # The pre-commit fault deliberately holds the business write transaction.
        before = ledger.status(self.reg, rid)
        busy = self.cli("workflow-resume", "--run-id", rid, expected=2)
        self.assertIn("WORKFLOW_BUSY", busy)
        (self.base / "exit").touch()
        proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 77)
        return rid, info["attempt_id"], before

    def test_D4_A24_A25_A26_after_commit_full_dag(self):
        rid, aid, before = self.crash("after_commit", full=True)
        self.assertEqual(before["tasks"][1]["accepted_attempt_id"], aid)
        after = self.cli("workflow-resume", "--run-id", rid)
        self.assertEqual(after["status"], "succeeded")
        self.assertEqual(before["tasks"][1], after["tasks"][1])
        self.assertEqual(after["tasks"][1]["attempt_count"], 1)
        self.assertEqual(after["outputs"]["T2"], before["outputs"]["T2"])
        with self.reg.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM productions").fetchone()[0], 5)
        self.assertEqual(after, self.cli("workflow-resume", "--run-id", rid))
        receipt(
            "D4",
            run_id=rid,
            before=before["tasks"][1],
            after=after["tasks"][1],
            recovered_status=after["status"],
            crashed_scheduler_exit=77,
            new_process_resume_exit=0,
        )

    def test_D5_A24_A27_uncaught_exit_before_db_commit(self):
        rid, _, before = self.crash("before_commit")
        self.assertFalse(before["outputs"]["T2"])
        with self.reg.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM outputs").fetchone()[0], 0)
            self.assertFalse(db.execute("SELECT 1 FROM artifacts WHERE key LIKE 'run:%'").fetchone())
        after = self.cli("workflow-resume", "--run-id", rid)
        self.assertEqual(after["tasks"][0]["attempt_count"], 2)
        self.assertEqual(after["status"], "succeeded")
        receipt("D5-before-commit", run_id=rid, before=before["tasks"][0], after=after["tasks"][0])

    def test_D5_A25_A27_unfinished_attempt_and_late_worker(self):
        rid, aid, before = self.crash("launched")
        self.assertEqual(before["tasks"][0]["status"], "running")
        work = self.reg.root / "attempts" / aid
        # Delay an actual worker delivery with the superseded request across recovery.
        late = subprocess.Popen(
            [sys.executable, "-m", "reproproof.research_runtime.worker", str(work)],
            stdin=subprocess.PIPE,
            cwd=ROOT,
        )
        try:
            after = self.cli("workflow-resume", "--run-id", rid)
        finally:
            late.communicate(b"G", timeout=20)
        self.assertEqual(late.returncode, 0)
        proposal = json.loads((work / "result.json").read_text())["proposal"]
        self.fault("STALE_ATTEMPT", scheduler.commit_result, self.reg, rid, aid, proposal, 1, None)
        self.assertEqual(after, ledger.status(self.reg, rid))
        self.assertNotEqual(after["tasks"][0]["accepted_attempt_id"], aid)
        receipt(
            "D5-late-worker",
            run_id=rid,
            rejected_attempt_id=aid,
            new_task=after["tasks"][0],
            late_worker_exit=late.returncode,
        )

    def test_A28_A30_recovery_exhaustion_does_not_reset_budget(self):
        rid, _, _ = self.crash("launched", max_attempts=1)
        after = self.cli("workflow-resume", "--run-id", rid, expected=1)
        self.assertEqual(after["tasks"][0]["error"], "RETRY_EXHAUSTED")
        self.assertEqual(after, self.cli("workflow-resume", "--run-id", rid, expected=1))

    def test_D6_A29_real_cancel_covers_renderer(self):
        rid = self.setup_run()
        proc = self.spawn(rid, "slow_plot")
        marker = self.await_path("registry/attempts/*/renderer.pid", proc)
        pid = int(marker.read_text())
        self.assertTrue(alive(pid))
        self.assertTrue(self.cli("workflow-cancel", "--run-id", rid)["cancel_requested"])
        proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(alive(pid))
        s = ledger.status(self.reg, rid)
        self.assertEqual(s["status"], "cancelled")
        self.assertEqual(s["tasks"][4]["attempt_count"], 0)
        self.assertFalse(s["outputs"]["T4"])
        self.assertFalse(self.cli("workflow-cancel", "--run-id", rid)["changed"])
        receipt(
            "D6-cancel",
            run_id=rid,
            renderer_reaped=True,
            task=s["tasks"][3],
            report_attempts=s["tasks"][4]["attempt_count"],
        )

    def test_D6_A28_A29_real_timeout_covers_renderer(self):
        rid = self.setup_run(change=lambda b: b["limits"].update(timeout_seconds=12, max_attempts=1))
        proc = self.spawn(rid, "slow_plot")
        pid = int(self.await_path("registry/attempts/*/renderer.pid", proc).read_text())
        proc.communicate(timeout=25)
        self.assertEqual(proc.returncode, 1)
        self.assertFalse(alive(pid))
        s = ledger.status(self.reg, rid)
        self.assertEqual(s["status"], "failed")
        self.assertEqual(s["tasks"][4]["status"], "blocked")
        self.assertEqual(s["tasks"][3]["attempt_count"], 1)
        with self.reg.db() as db:
            a = json.loads(db.execute("SELECT data FROM attempts WHERE task='T4'").fetchone()[0])
            self.assertEqual((a["error"], a["status"]), ("ATTEMPT_TIMEOUT", "timed_out"))
        receipt("D6-timeout", run_id=rid, renderer_reaped=True, attempt=a, terminal=s["status"])

    def test_A29_cancel_wins_before_fence_and_queued_cancel(self):
        rid = self.setup_run({"T2"})
        self.assertTrue(ledger.cancel(self.reg, rid)["changed"])
        self.assertEqual(ledger.status(self.reg, rid)["status"], "cancelled")
        rid = ledger.create(self.reg, self.src / "binding.json", "second")["run_id"]

        def hook(stage, tid, aid):
            if stage == "launched":
                ledger.cancel(self.reg, rid)

        s = scheduler.schedule(self.reg, rid, hook=hook)
        self.assertEqual(s["status"], "cancelled")
        self.assertFalse(s["outputs"]["T2"])

    def test_A29_ctrl_c_recovery(self):
        rid = self.setup_run({"T2"})

        def interrupt(stage, *args):
            if stage == "launched":
                raise KeyboardInterrupt

        s = scheduler.schedule(self.reg, rid, hook=interrupt)
        self.assertEqual(s["status"], "interrupted")
        self.assertEqual(self.cli("workflow-resume", "--run-id", rid)["tasks"][0]["attempt_count"], 2)

    def test_A28_worker_exit_retries_only_until_budget(self):
        rid = self.setup_run({"T2"})
        count = []

        def factory(work):
            count.append(work)
            return (
                Worker(work, [sys.executable, "-c", "import sys;sys.stdin.buffer.read(1);sys.exit(7)"])
                if len(count) == 1
                else Worker(work)
            )

        result = scheduler.schedule(self.reg, rid, worker_factory=factory)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["tasks"][0]["attempt_count"], 2)

    def test_A24_report_transaction_rolls_back_claims_and_outputs_together(self):
        rid = self.setup_run()

        def fault(stage, tid, aid):
            if tid == "T5" and stage == "before_commit":
                raise sqlite3.OperationalError("controlled commit boundary")

        with self.assertRaises(sqlite3.OperationalError):
            scheduler.schedule(self.reg, rid, hook=fault)
        with self.reg.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM claims").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM links").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM evidence").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM outputs WHERE task='T5'").fetchone()[0], 0)
        state = self.cli("workflow-resume", "--run-id", rid)
        self.assertEqual([t["attempt_count"] for t in state["tasks"]], [1, 1, 1, 1, 2])

    def test_A29_cancel_after_process_death_finishes_without_new_attempt(self):
        rid, aid, _ = self.crash("launched")
        requested = ledger.cancel(self.reg, rid)
        self.assertTrue(requested["cancel_requested"])
        result = self.cli("workflow-resume", "--run-id", rid, expected=1)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["tasks"][0]["attempt_count"], 1)
