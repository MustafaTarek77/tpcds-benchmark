"""Integration checks for timeouts, durable recovery and fingerprint guards."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from recoverable.runner import StopToken, attempts, execute, load_run, prepare
from recoverable.storage import IntegrityError, Journal


@unittest.skipUnless(sys.platform == "linux", "Initial runner uses Linux worker parent-death cleanup")
class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "fixture.duckdb"
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("CREATE TABLE facts AS SELECT range AS id FROM range(10)")
        self.run = self.root / "run"

    def prepare(self, queries=None, **overrides):
        settings = {
            "threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
            "startup_timeout_seconds": 15, "warmups": 0, "trials": 1, "mode": "performance",
            **overrides,
        }
        queries = queries or [{"id": "count", "sql": "SELECT count(*) FROM facts"}]
        return prepare(self.run, self.database, queries, settings, {"kind": "test_fixture"})

    def journal(self):
        return Journal(self.run)

    def start_coordinator(self):
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts/run_benchmark.py"), "run", "--run-dir", str(self.run)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.addCleanup(lambda: process.kill() if process.poll() is None else None)
        return process

    def wait_for_slow_query(self, process):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            journal = self.journal()
            if any(event["event"] == "attempt_started" and event["query_id"] == "slow" for event in journal.events):
                return next(event["worker_pid"] for event in reversed(journal.events) if event["event"] == "segment_started")
            if process.poll() is not None:
                self.fail(f"Coordinator exited before the slow query: {process.communicate()}")
            time.sleep(0.005)
        self.fail("Coordinator never started the slow query")

    def slow_workload(self):
        return [
            {"id": "first", "sql": "SELECT count(*) FROM facts"},
            {"id": "slow", "sql": "SELECT sum(sin(i)) FROM range(20000000) AS t(i)"},
            {"id": "last", "sql": "SELECT 42"},
        ]

    def test_complete_trials_and_warmup_are_distinct(self):
        self.prepare(warmups=1, trials=2)
        (self.run / "state.json").write_text("stale or damaged cache")
        report = execute(self.run, "run")
        history = attempts(self.journal())
        self.assertEqual([attempt["phase"] for attempt in history], ["warmup", "measurement", "measurement"])
        self.assertEqual([attempt["rows"] for attempt in history], [1, 1, 1])
        self.assertTrue(all(attempt["elapsed_ms"] >= 0 for attempt in history))
        self.assertEqual(report["worker_segments"], 1)
        self.assertTrue(report["eligible_for_uninterrupted_performance_comparison"])
        with self.assertRaisesRegex(IntegrityError, "already started"):
            execute(self.run, "run")

    def test_timeout_continues_and_retry_preserves_original_attempt(self):
        self.prepare(self.slow_workload(), timeout_seconds=0.02)
        report = execute(self.run, "run")
        history = attempts(self.journal())
        self.assertEqual([attempt["status"] for attempt in history], ["SUCCESS", "TIMEOUT", "SUCCESS"])
        self.assertIsNone(history[1]["elapsed_ms"])
        self.assertFalse(report["eligible_for_uninterrupted_performance_comparison"])
        before = (self.run / "attempts.jsonl").read_bytes()
        resumed = execute(self.run, "resume")
        self.assertEqual(resumed["attempt_count"], 3, "resume must not retry failures implicitly")
        retried = execute(self.run, "retry", retry_queries=["slow"], timeout_override=5)
        history = attempts(self.journal())
        self.assertEqual([attempt["status"] for attempt in history], ["SUCCESS", "TIMEOUT", "SUCCESS", "SUCCESS"])
        self.assertEqual(history[1]["timeout_seconds"], 0.02)
        self.assertEqual(history[-1]["timeout_seconds"], 5)
        self.assertTrue((self.run / "attempts.jsonl").read_bytes().startswith(before))
        self.assertTrue(retried["all_tasks_successful"])
        self.assertFalse(retried["eligible_for_uninterrupted_performance_comparison"])

    def test_sql_error_is_saved_and_next_query_runs(self):
        self.prepare([{"id": "bad", "sql": "SELECT * FROM absent_table"}, {"id": "good", "sql": "SELECT 1"}])
        report = execute(self.run, "run")
        history = attempts(self.journal())
        self.assertEqual([attempt["status"] for attempt in history], ["ERROR", "SUCCESS"])
        self.assertIn("absent_table", history[0]["error"])
        self.assertEqual(report["worker_segments"], 2)

    def test_sigkill_recovers_unfinished_work_without_repeating_success(self):
        self.prepare(self.slow_workload())
        process = self.start_coordinator()
        worker_pid = self.wait_for_slow_query(process)
        process.kill()
        process.communicate(timeout=5)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = Path(f"/proc/{worker_pid}/stat")
            if not state.exists() or state.read_text().split()[2] == "Z":
                break
            time.sleep(0.01)
        else:
            self.fail("Busy worker survived coordinator SIGKILL")
        self.assertEqual(attempts(self.journal())[-1]["status"], "RUNNING")
        report = execute(self.run, "resume")
        history = attempts(self.journal())
        self.assertEqual(sum(a["query_id"] == "first" for a in history), 1)
        self.assertEqual([a["status"] for a in history if a["query_id"] == "slow"], ["INTERRUPTED", "SUCCESS"])
        self.assertTrue(report["all_tasks_successful"])
        self.assertFalse(report["eligible_for_uninterrupted_performance_comparison"])

    def test_sigterm_and_single_writer_lock(self):
        self.prepare(self.slow_workload())
        process = self.start_coordinator()
        self.wait_for_slow_query(process)
        with self.assertRaisesRegex(IntegrityError, "writer lock"):
            execute(self.run, "resume")
        process.send_signal(signal.SIGTERM)
        process.communicate(timeout=5)
        self.assertEqual(process.returncode, 130)
        self.assertEqual(attempts(self.journal())[-1]["status"], "INTERRUPTED")
        self.assertTrue(execute(self.run, "resume")["all_tasks_successful"])

    def test_worker_crash_is_recorded_and_later_queries_continue(self):
        self.prepare(self.slow_workload())
        process = self.start_coordinator()
        worker_pid = self.wait_for_slow_query(process)
        os.kill(worker_pid, signal.SIGKILL)
        output = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 1, output)
        history = attempts(self.journal())
        self.assertEqual([a["status"] for a in history], ["SUCCESS", "WORKER_CRASH", "SUCCESS"])

    def test_changed_database_is_rejected_before_execution(self):
        self.prepare()
        before = (self.run / "attempts.jsonl").read_bytes()
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("INSERT INTO facts VALUES (999)")
        with self.assertRaisesRegex(IntegrityError, "Database fingerprint"):
            execute(self.run, "run")
        self.assertEqual((self.run / "attempts.jsonl").read_bytes(), before)

    def test_changed_sql_and_manifest_are_rejected(self):
        manifest = self.prepare()
        sql_path = self.run / manifest["queries"][0]["path"]
        original = sql_path.read_bytes()
        sql_path.write_text("SELECT 999")
        with self.assertRaisesRegex(IntegrityError, "Frozen SQL changed"):
            execute(self.run, "run")
        sql_path.write_bytes(original)
        manifest["settings"]["threads"] = 2
        (self.run / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(IntegrityError, "Manifest differs"):
            execute(self.run, "run")

    def test_torn_tail_is_archived_and_committed_corruption_is_rejected(self):
        self.prepare()
        execute(self.run, "run")
        with (self.run / "attempts.jsonl").open("ab") as output:
            output.write(b'{"event":"unfinished')
        execute(self.run, "resume")
        archives = list(self.run.glob("journal-tail-*.bin"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].read_bytes(), b'{"event":"unfinished')
        self.assertEqual(len(attempts(self.journal())), 1)
        with (self.run / "attempts.jsonl").open("ab") as output:
            output.write(b'{"event":"corrupt"}\n')
        with self.assertRaisesRegex(IntegrityError, "Invalid committed journal"):
            load_run(self.run)

    def test_prepare_rejects_mutating_and_multistatement_sql(self):
        for sql in ("DELETE FROM facts", "SELECT 1; SELECT 2"):
            with self.subTest(sql=sql), self.assertRaisesRegex(ValueError, "exactly one SELECT"):
                self.prepare([{"id": "bad", "sql": sql}])

    def test_signal_during_commit_keeps_memory_and_durable_chain_consistent(self):
        self.prepare()
        journal = self.journal()
        actual_fsync = os.fsync

        def interrupt_after_sync(descriptor):
            actual_fsync(descriptor)
            os.kill(os.getpid(), signal.SIGTERM)

        stop = StopToken()
        previous = signal.signal(signal.SIGTERM, stop.handle)
        try:
            with patch("recoverable.storage.os.fsync", side_effect=interrupt_after_sync):
                journal.append("commit_signal_test")
                deadline = time.monotonic() + 1
                while not stop.requested and time.monotonic() < deadline:
                    time.sleep(0.001)
                with self.assertRaises(KeyboardInterrupt):
                    stop.check()
        finally:
            signal.signal(signal.SIGTERM, previous)
        self.assertEqual(journal.events, self.journal().events)
        journal.append("after_signal")
        self.assertEqual(journal.events, self.journal().events)


if __name__ == "__main__":
    unittest.main()
