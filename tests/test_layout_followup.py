"""Repeatability classifications, input isolation, and fixed-candidate holdout checks."""

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from advisor.followup import followup, regression_summary
from recoverable.runner import database_identity, load_run, prepare, runtime_identity
from recoverable.storage import IntegrityError, digest, file_hash


POLICY = {"expected_workload_runs": 100, "minimum_runtime_gain": .05,
          "max_query_regression_ratio": .25, "query_regression_absolute_floor_ms": 2}


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.samples = [{"candidate": name, "round": block, "eligible": True,
                         "measurements": [{"query_id": "q", "trial": trial, "status": "SUCCESS", "rows": 1,
                                           "elapsed_ms": value} for trial in range(1, 4)]}
                        for name, value in [("original", 10), ("candidate-04", 20)] for block in range(1, 5)]

    def summary(self):
        return regression_summary(self.samples, "candidate-04", ["q"], 4, 3, POLICY)

    def test_repeatable_slowdown_uses_four_blocks_not_twelve_independent_trials(self):
        report = self.summary()
        row = report["query_comparisons"][0]
        self.assertEqual(row["repeatability"], "reproduced")
        self.assertEqual(row["regressed_blocks"], 4)
        self.assertEqual(row["paired_blocks"], 4)
        self.assertIsNone(report["recommended_layout"])

    def test_non_reproduced_and_inconclusive_are_distinct(self):
        for sample in self.samples:
            if sample["candidate"] == "candidate-04":
                for row in sample["measurements"]:
                    row["elapsed_ms"] = 11
        self.assertEqual(self.summary()["query_comparisons"][0]["repeatability"], "not_reproduced")
        for sample in self.samples:
            if sample["candidate"] == "candidate-04" and sample["round"] < 3:
                for row in sample["measurements"]:
                    row["elapsed_ms"] = 20
        self.assertEqual(self.summary()["query_comparisons"][0]["repeatability"], "inconclusive")

    def test_failed_missing_and_duplicate_trials_cannot_produce_findings(self):
        saved = copy.deepcopy(self.samples)
        self.samples[-1]["eligible"] = False
        self.assertFalse(self.summary()["comparison_complete"])
        self.assertEqual(self.summary()["query_comparisons"], [])
        self.samples = copy.deepcopy(saved)
        self.samples[-1]["measurements"].pop()
        self.assertFalse(self.summary()["comparison_complete"])
        self.samples = saved + [saved[0]]
        with self.assertRaisesRegex(IntegrityError, "duplicate"):
            self.summary()

    def test_output_count_change_invalidates_diagnostic(self):
        self.samples[-1]["measurements"][0]["rows"] = 2
        self.assertFalse(self.summary()["comparison_complete"])


class FollowupIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "original.duckdb"
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("CREATE TABLE store_sales(k INTEGER)")
            connection.execute("INSERT INTO store_sales VALUES (3),(1),(1),(NULL)")
        self.candidate = self.root / "candidate.duckdb"
        shutil.copyfile(self.database, self.candidate)
        self.settings = {"threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
                         "startup_timeout_seconds": 15, "warmups": 1, "trials": 1, "mode": "performance"}
        self.source = self.root / "source"
        manifest = prepare(self.source, self.database, [{"id": "1", "sql": "SELECT * FROM store_sales WHERE k>0"}],
                           self.settings, {"kind": "benchbox_tpcds", "seed": 42, "requested_scale": 1})
        self.pilot = self.root / "pilot"
        self.pilot.mkdir()
        parent = {"comparison_complete": True, "policy": POLICY,
                  "builds": {name: {"database": database_identity(path), "order_by": keys,
                                     "build_seconds": 1, "database_bytes": path.stat().st_size}
                             for name, path, keys in [("original", self.database, []), ("candidate-04", self.candidate, ["k"])]},
                  "provenance": {"status": "COMPLETED", "runtime": runtime_identity(),
                                 "source_run_dir": str(self.source), "source_manifest_sha256": digest(manifest),
                                 "settings": self.settings, "query_weights": {"1": 1}}}
        (self.pilot / "comparison.json").write_text(json.dumps(parent))

    def test_real_diagnostics_keep_parent_and_databases_unchanged(self):
        before = [file_hash(path) for path in [self.database, self.candidate, self.pilot / "comparison.json"]]
        result = followup(self.pilot, self.root / "diagnostic", "regression", query_ids=["1"], rounds=4, trials=3)
        self.assertTrue(result["comparison_complete"])
        self.assertIsNone(result["recommended_layout"])
        self.assertEqual(before, [file_hash(path) for path in [self.database, self.candidate, self.pilot / "comparison.json"]])
        samples = json.loads((self.root / "diagnostic" / "samples.json").read_text())
        self.assertEqual(len(samples), 8)
        self.assertTrue(all(len(sample["measurements"]) == 3 for sample in samples))

    def test_holdout_freezes_new_sql_without_voting_or_changing_policy(self):
        sql = "SELECT * FROM store_sales WHERE k>2"
        with patch("run_benchmark.generate_queries", return_value=[{"id": "1", "sql": sql}]) as generate:
            result = followup(self.pilot, self.root / "holdout", "holdout", rounds=4)
        generate.assert_called_once_with("all", 123, 1)
        self.assertTrue(result["comparison_complete"])
        self.assertEqual(result["provenance"]["changed_sql_parts"], 1)
        self.assertEqual(result["provenance"]["policy_unchanged"], POLICY)
        for path in (self.root / "holdout" / "runs").glob("*/*"):
            manifest, _, frozen = load_run(path)
            self.assertEqual(frozen["1"], sql)
            self.assertEqual(manifest["settings"], self.settings)

    def test_changed_measurement_database_and_same_seed_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "different parameter seed"):
            followup(self.pilot, self.root / "same-seed", "holdout", workload_seed=42)
        with duckdb.connect(str(self.candidate)) as connection:
            connection.execute("INSERT INTO store_sales VALUES (99)")
        with self.assertRaisesRegex(IntegrityError, "changed since parent"):
            followup(self.pilot, self.root / "changed", "regression", query_ids=["1"], rounds=4)
        self.assertFalse((self.root / "changed").exists())

    def test_platform_only_change_requires_acknowledgment_and_software_change_is_rejected(self):
        path = self.pilot / "comparison.json"
        parent = json.loads(path.read_text())
        parent["provenance"]["runtime"]["platform"] = "older-kernel"
        path.write_text(json.dumps(parent))
        with self.assertRaisesRegex(IntegrityError, "platform-only"):
            followup(self.pilot, self.root / "no-ack", "regression", query_ids=["1"], rounds=4)
        result = followup(self.pilot, self.root / "ack", "regression", query_ids=["1"], rounds=4, allow_platform_change=True)
        self.assertTrue(result["comparison_complete"])
        self.assertTrue(result["provenance"]["platform_change_acknowledged"])
        parent["provenance"]["runtime"]["runner_code_sha256"] = "changed-code"
        path.write_text(json.dumps(parent))
        with self.assertRaisesRegex(IntegrityError, "software/environment"):
            followup(self.pilot, self.root / "bad-code", "regression", query_ids=["1"], rounds=4, allow_platform_change=True)


if __name__ == "__main__":
    unittest.main()
