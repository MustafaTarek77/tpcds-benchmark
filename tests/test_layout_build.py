"""Physical rewrite guards and exact NULL/duplicate preservation."""

import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from advisor.building import build_candidate, verify_target
from layout_advisor import candidate_vote
from recoverable.runner import prepare
from recoverable.storage import IntegrityError, file_hash


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "original.duckdb"
        with duckdb.connect(str(self.database)) as connection:
            connection.execute('CREATE TABLE store_sales (k INTEGER, v INTEGER NOT NULL CHECK(v>0))')
            connection.execute('INSERT INTO store_sales VALUES (3,1),(1,2),(1,2),(NULL,3),(2,4)')
            connection.execute('CREATE TABLE untouched (id INTEGER PRIMARY KEY)')
            connection.execute('INSERT INTO untouched VALUES (99)')
            connection.execute('CREATE VIEW sales_view AS SELECT * FROM store_sales')
        self.run = self.root / "run"
        self.votes = self.root / "votes"
        self.output = self.root / "built"
        self.freeze()

    def freeze(self):
        prepare(self.run, self.database, [{"id": "q", "sql": "SELECT * FROM store_sales WHERE k>1"}], {
            "threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
            "startup_timeout_seconds": 15, "warmups": 0, "trials": 1, "mode": "coverage",
        }, {"kind": "test_fixture"})
        candidate_vote(self.run, self.votes)

    def test_build_preserves_nulls_duplicates_schema_views_and_source(self):
        before = file_hash(self.database)
        result = build_candidate(self.votes, "candidate-01", self.output, "128MB")
        self.assertEqual(file_hash(self.database), before)
        self.assertTrue(result["validation"]["target_bag"]["equal"])
        self.assertEqual(result["validation"]["target_bag"]["candidate_rows"], 5)
        self.assertFalse(result["measured"])
        self.assertIsNone(result["recommended_layout"])
        self.assertEqual(file_hash(self.output / "layout.duckdb"), result["database"]["sha256"])
        with duckdb.connect(str(self.output / "layout.duckdb"), read_only=True) as connection:
            self.assertEqual(connection.execute('SELECT * FROM sales_view').fetchall(), [(1,2),(1,2),(2,4),(3,1),(None,3)])
            self.assertEqual(connection.execute('SELECT * FROM untouched').fetchall(), [(99,)])
            self.assertEqual(connection.execute("SELECT count(*) FROM duckdb_constraints() WHERE table_name='store_sales'").fetchone()[0], 2)
        with self.assertRaisesRegex(ValueError, "already exists"):
            build_candidate(self.votes, "candidate-01", self.output)

    def test_original_control_is_byte_identical(self):
        result = build_candidate(self.votes, "original", self.output, "128MB")
        self.assertEqual(result["database"]["sha256"], file_hash(self.database))
        self.assertEqual(result["timings_seconds"]["rewrite_analyze_checkpoint"], 0)

    def test_unknown_candidate_and_changed_shortlist_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown"):
            build_candidate(self.votes, "missing", self.output)
        path = self.votes / "layout_candidates.json"
        data = json.loads(path.read_text())
        data["candidates"][1]["order_by"] = ["v"]
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(IntegrityError, "Shortlist differs"):
            build_candidate(self.votes, "candidate-01", self.output)
        self.assertFalse(self.output.exists())

    def test_changed_database_and_sql_are_rejected(self):
        manifest = json.loads((self.run / "manifest.json").read_text())
        sql = self.run / manifest["queries"][0]["path"]
        old_sql = sql.read_text()
        sql.write_text("SELECT 1")
        with self.assertRaisesRegex(IntegrityError, "Frozen SQL changed"):
            build_candidate(self.votes, "candidate-01", self.output)
        sql.write_text(old_sql)
        with duckdb.connect(str(self.database)) as connection:
            connection.execute('INSERT INTO store_sales VALUES (4,5)')
        with self.assertRaisesRegex(IntegrityError, "Database fingerprint"):
            build_candidate(self.votes, "candidate-01", self.output)

    def test_exact_validation_detects_same_count_different_multiplicity(self):
        with duckdb.connect() as connection:
            connection.execute('CREATE TABLE store_sales AS SELECT * FROM (VALUES (1),(2),(2)) t(k)')
            connection.execute("ATTACH ':memory:' AS advisor_source")
            connection.execute('CREATE TABLE advisor_source.main.store_sales AS SELECT * FROM (VALUES (1),(1),(2)) t(k)')
            with self.assertRaisesRegex(IntegrityError, "exact EXCEPT ALL"):
                verify_target(connection, "store_sales")

    def test_unsupported_target_index_is_rejected_without_output(self):
        with duckdb.connect(str(self.database)) as connection:
            connection.execute('CREATE INDEX key_index ON store_sales(k)')
        self.run, self.votes = self.root / "indexed-run", self.root / "indexed-votes"
        self.freeze()
        with self.assertRaisesRegex(ValueError, "without indexes"):
            build_candidate(self.votes, "candidate-01", self.output)
        self.assertFalse(self.output.exists())

    def test_validation_failure_never_publishes_candidate(self):
        before = file_hash(self.database)
        with patch("advisor.building.verify_target", side_effect=IntegrityError("injected validation failure")):
            with self.assertRaisesRegex(IntegrityError, "injected validation failure"):
                build_candidate(self.votes, "candidate-01", self.output, "128MB")
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob(".built.build-*")))
        self.assertEqual(file_hash(self.database), before)

    def test_generated_columns_are_rejected_before_rewrite(self):
        with duckdb.connect(str(self.database)) as connection:
            connection.execute('DROP VIEW sales_view')
            connection.execute('DROP TABLE store_sales')
            connection.execute('CREATE TABLE store_sales (k INTEGER, v INTEGER GENERATED ALWAYS AS (k+1))')
            connection.execute('INSERT INTO store_sales(k) VALUES (1),(2)')
        self.run, self.votes = self.root / "generated-run", self.root / "generated-votes"
        self.freeze()
        with self.assertRaisesRegex(ValueError, "without indexes/defaults"):
            build_candidate(self.votes, "candidate-01", self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
