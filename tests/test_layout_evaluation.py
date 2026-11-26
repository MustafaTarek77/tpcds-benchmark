"""Recommendation guardrails and real runner integration, without timing assertions."""

import copy
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from advisor.evaluation import compare_layouts, round_orders, summarize
from layout_advisor import candidate_vote
from recoverable.runner import load_run, prepare
from recoverable.storage import IntegrityError, file_hash


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        self.builds = {
            "original": {"build_seconds": 1, "order_by": [], "database_bytes": 100},
            "candidate-01": {"build_seconds": 2, "order_by": ["k"], "database_bytes": 110},
        }
        self.samples = [{"candidate": name, "round": trial, "eligible": True,
                         "measurements": [{"query_id": query, "status": "SUCCESS", "elapsed_ms": duration, "rows": 1}
                                          for query in ("a", "b")]}
                        for name, duration in [("original", 100), ("candidate-01", 60)]
                        for trial in range(1, 4)]

    def report(self, **options):
        return summarize(self.samples, self.builds, {"a": 1, "b": 1}, 3, **options)

    def test_measured_gain_with_amortized_build_cost_can_win(self):
        report = self.report()
        self.assertEqual(report["recommended_layout"], "candidate-01")
        candidate = report["layouts"][1]
        self.assertEqual(candidate["break_even_workload_runs"], 13)
        self.assertEqual(candidate["amortized_ms_per_workload"], 130)

    def test_build_cost_can_retain_original_despite_faster_queries(self):
        report = self.report(expected_runs=1)
        self.assertEqual(report["recommended_layout"], "original")
        self.assertIn("Build overhead", str(report["layouts"][1]["rejection_reasons"]))

    def test_single_query_regression_rejects_faster_overall_candidate(self):
        for sample in self.samples:
            if sample["candidate"] == "candidate-01":
                sample["measurements"][0]["elapsed_ms"] = 130
                sample["measurements"][1]["elapsed_ms"] = 1
        report = self.report()
        self.assertEqual(report["recommended_layout"], "original")
        self.assertEqual(report["layouts"][1]["regressed_query_ids"], ["a"])

    def test_tiny_timing_noise_respects_absolute_floor(self):
        for sample in self.samples:
            if sample["candidate"] == "original":
                sample["measurements"][0]["elapsed_ms"] = .2
            else:
                sample["measurements"][0]["elapsed_ms"] = .8
        self.assertEqual(self.report()["layouts"][1]["regressed_query_ids"], [])

    def test_small_gain_and_failures_do_not_make_a_winner(self):
        for sample in self.samples:
            if sample["candidate"] == "candidate-01":
                for row in sample["measurements"]:
                    row["elapsed_ms"] = 98
        self.assertEqual(self.report()["recommended_layout"], "original")
        self.samples[-1]["eligible"] = False
        report = self.report()
        self.assertFalse(report["comparison_complete"])
        self.assertIsNone(report["recommended_layout"])

    def test_result_row_count_mismatch_invalidates_comparison(self):
        self.samples[-1]["measurements"][0]["rows"] = 9
        report = self.report()
        self.assertFalse(report["comparison_complete"])
        self.assertIsNone(report["recommended_layout"])

    def test_missing_duplicate_and_incomplete_results_fail_closed(self):
        original = copy.deepcopy(self.samples)
        self.samples.pop()
        self.assertIsNone(self.report()["recommended_layout"])
        self.samples = original + [original[0]]
        with self.assertRaisesRegex(IntegrityError, "Duplicate"):
            self.report()
        self.samples = original
        self.samples[-1]["measurements"].pop()
        self.assertIsNone(self.report()["recommended_layout"])

    def test_order_balances_positions_and_is_seeded(self):
        ids = ["original", "candidate-01", "candidate-02"]
        orders = round_orders(ids, 3, 42)
        self.assertEqual(orders, round_orders(ids, 3, 42))
        for index in range(3):
            self.assertEqual({order[index] for order in orders}, set(ids))


class ComparisonIntegrationTests(unittest.TestCase):
    def test_full_pipeline_keeps_source_and_builds_immutable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "source.duckdb"
            with duckdb.connect(str(database)) as connection:
                connection.execute("CREATE TABLE store_sales(k INT, v INT)")
                connection.execute("INSERT INTO store_sales VALUES (3,1),(1,2),(1,2),(NULL,3)")
            before = file_hash(database)
            run = root / "source-run"
            prepare(run, database, [{"id": "q", "sql": "SELECT * FROM store_sales WHERE k>0"}], {
                "threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
                "startup_timeout_seconds": 15, "warmups": 0, "trials": 1, "mode": "coverage",
            }, {"kind": "test_fixture"})
            votes = root / "votes"
            candidate_vote(run, votes, top_columns=1, max_pairs=0)
            with self.assertRaisesRegex(ValueError, "unique known shortlist"):
                compare_layouts(votes, root / "bad-selection", candidate_ids=["original", "unknown"])
            output = root / "comparison"
            report = compare_layouts(votes, output, rounds=3, threads=1, memory_limit="128MB", timeout_seconds=5)
            self.assertTrue(report["comparison_complete"])
            self.assertEqual(file_hash(database), before)
            self.assertIn(report["recommended_layout"], {"original", "candidate-01"})
            self.assertEqual(json.loads((output / "plan.json").read_text())["status"], "COMPLETED")
            self.assertEqual(report["provenance"]["status"], "COMPLETED")
            self.assertTrue((output / "code-snapshot" / "evaluation.py").is_file())
            for path in (output / "builds").glob("*/build.json"):
                built = json.loads(path.read_text())
                self.assertEqual(file_hash(built["database"]["path"]), built["database"]["sha256"])
            for run_dir in (output / "runs").glob("*/*"):
                manifest, _, frozen = load_run(run_dir)
                self.assertEqual(frozen["q"], "SELECT * FROM store_sales WHERE k>0")
                self.assertEqual(manifest["settings"]["warmups"], 1)
                self.assertEqual(manifest["settings"]["mode"], "performance")
            with self.assertRaisesRegex(ValueError, "already exists"):
                compare_layouts(votes, output)

    def test_edit_between_trials_is_rejected_before_execution(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "source.duckdb"
            with duckdb.connect(str(database)) as connection:
                connection.execute("CREATE TABLE store_sales(k INT)")
                connection.execute("INSERT INTO store_sales VALUES (1),(2)")
            source = root / "source-run"
            prepare(source, database, [{"id": "q", "sql": "SELECT * FROM store_sales WHERE k>0"}], {
                "threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
                "startup_timeout_seconds": 15, "warmups": 0, "trials": 1, "mode": "coverage",
            }, {"kind": "test_fixture"})
            votes, output = root / "votes", root / "comparison"
            candidate_vote(source, votes, top_columns=1, max_pairs=0)

            def corrupt_other_database(run_dir, action):
                current = json.loads((run_dir / "manifest.json").read_text())["database"]["path"]
                for path in (output / "measurement-databases").glob("*/layout.duckdb"):
                    if str(path) != current:
                        with duckdb.connect(str(path)) as connection:
                            connection.execute("INSERT INTO store_sales VALUES (99)")

            with patch("advisor.evaluation.execute", side_effect=corrupt_other_database) as execution:
                with self.assertRaisesRegex(IntegrityError, "changed since statistics normalization"):
                    compare_layouts(votes, output, rounds=3, threads=1, memory_limit="128MB")
                self.assertEqual(execution.call_count, 1)
            self.assertFalse((output / "comparison.json").exists())
            self.assertEqual(json.loads((output / "plan.json").read_text())["status"], "INTERRUPTED_OR_ERROR")


if __name__ == "__main__":
    unittest.main()
