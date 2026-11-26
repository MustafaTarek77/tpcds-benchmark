"""Evidence-based shortlist tests, including scopes that must not invent votes."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from advisor.voting import vote_workload
from layout_advisor import candidate_vote
from recoverable.runner import prepare
from recoverable.storage import IntegrityError, file_hash


SCHEMA = {
    "store_sales": {
        "id": "INTEGER", "ss_sold_date_sk": "INTEGER", "ss_other_date_sk": "INTEGER",
        "ss_customer_sk": "INTEGER", "ss_amount": "INTEGER",
    },
    "date_dim": {"id": "INTEGER", "d_date_sk": "INTEGER", "d_year": "INTEGER"},
}


class VotingTests(unittest.TestCase):
    def analyze(self, sql, **options):
        return vote_workload([{"id": "q", "sql": sql}], SCHEMA, "store_sales", **options)

    def columns(self, report):
        return {column["column"]: column for column in report["column_votes"]}

    def test_repeated_predicates_and_roles_do_not_multiply_votes(self):
        report = self.analyze("SELECT ss_customer_sk FROM store_sales WHERE ss_customer_sk = 1 AND ss_customer_sk > 0 GROUP BY ss_customer_sk ORDER BY ss_customer_sk")
        column = self.columns(report)["ss_customer_sk"]
        self.assertEqual(column["vote_score"], 4)
        self.assertEqual(column["query_part_count"], 1)
        self.assertEqual(column["role_query_counts"]["direct_filter"], 1)
        self.assertEqual(column["role_query_counts"]["group_key"], 1)

    def test_dimension_filter_votes_for_fact_join_key(self):
        report = self.analyze("SELECT s.ss_amount FROM store_sales s, date_dim d WHERE s.ss_sold_date_sk=d.d_date_sk AND d.d_year=2001")
        column = self.columns(report)["ss_sold_date_sk"]
        self.assertEqual(column["vote_score"], 3)
        self.assertEqual(column["role_query_counts"]["filtered_join"], 1)
        self.assertEqual(column["role_query_counts"]["join_key"], 1)
        self.assertIn("date_dim.d_year", str(column["evidence"]))

    def test_distinct_dimension_aliases_are_not_conflated(self):
        report = self.analyze("SELECT s.ss_amount FROM store_sales s JOIN date_dim d1 ON s.ss_sold_date_sk=d1.d_date_sk JOIN date_dim d2 ON s.ss_other_date_sk=d2.d_date_sk WHERE d1.d_year=2001")
        columns = self.columns(report)
        self.assertEqual(columns["ss_sold_date_sk"]["vote_score"], 3)
        self.assertEqual(columns["ss_other_date_sk"]["vote_score"], 1)
        self.assertEqual(columns["ss_other_date_sk"]["role_query_counts"]["filtered_join"], 0)

    def test_pass_through_cte_resolves_to_original_fact_column(self):
        report = self.analyze("WITH sales AS (SELECT ss_sold_date_sk AS sold, ss_amount FROM store_sales) SELECT s.ss_amount FROM sales s JOIN date_dim d ON s.sold=d.d_date_sk WHERE d.d_year=2001")
        self.assertEqual(self.columns(report)["ss_sold_date_sk"]["vote_score"], 3)

    def test_aggregate_output_is_not_mistaken_for_base_filter(self):
        report = self.analyze("WITH totals AS (SELECT ss_customer_sk, sum(ss_amount) amount FROM store_sales GROUP BY ss_customer_sk) SELECT ss_customer_sk FROM totals WHERE amount > 10 ORDER BY ss_customer_sk")
        columns = self.columns(report)
        self.assertNotIn("ss_amount", columns)
        self.assertEqual(columns["ss_customer_sk"]["vote_score"], 0.5)
        self.assertIn("unsupported_lineage", [item["code"] for item in report["query_analysis"][0]["diagnostics"]])

    def test_nested_alias_collision_does_not_invent_relationship(self):
        report = self.analyze("SELECT s.ss_customer_sk FROM store_sales s WHERE EXISTS (SELECT 1 FROM date_dim s WHERE s.d_year=2001)")
        self.assertEqual(report["column_votes"], [])
        self.assertEqual(len(report["layout_candidates"]), 1)

    def test_unused_cte_does_not_vote_or_inflate_table_frequency(self):
        report = self.analyze("WITH unused AS (SELECT ss_customer_sk FROM store_sales WHERE ss_customer_sk=1) SELECT d_date_sk FROM date_dim")
        self.assertEqual(report["column_votes"], [])
        self.assertEqual([item["table"] for item in report["table_usage"]], ["date_dim"])

    def test_inner_cte_filter_is_not_unsafely_pushed_into_outer_scope(self):
        report = self.analyze("WITH dates AS (SELECT d_date_sk FROM date_dim WHERE d_year=2001) SELECT s.ss_amount FROM store_sales s JOIN dates d ON s.ss_sold_date_sk=d.d_date_sk")
        column = self.columns(report)["ss_sold_date_sk"]
        self.assertEqual(column["vote_score"], 1)
        self.assertEqual(column["role_query_counts"]["filtered_join"], 0)

    def test_outer_join_on_filter_and_disjunction_are_skipped(self):
        for sql in [
            "SELECT s.ss_amount FROM store_sales s LEFT JOIN date_dim d ON s.ss_sold_date_sk=d.d_date_sk AND d.d_year=2001",
            "SELECT ss_amount FROM store_sales WHERE ss_customer_sk=1 OR ss_sold_date_sk=2",
        ]:
            with self.subTest(sql=sql):
                report = self.analyze(sql)
                self.assertEqual(report["column_votes"], [])
                self.assertTrue(report["query_analysis"][0]["diagnostics"])

    def test_ambiguous_columns_abstain_instead_of_guessing(self):
        report = self.analyze("SELECT id FROM store_sales s, date_dim d WHERE id=1")
        self.assertEqual(report["query_analysis"][0]["status"], "unresolved")
        self.assertEqual(report["column_votes"], [])

    def test_query_weights_change_ranking_and_zero_excludes_query(self):
        workload = [
            {"id": "date", "sql": "SELECT ss_amount FROM store_sales WHERE ss_sold_date_sk=1"},
            {"id": "customer", "sql": "SELECT ss_amount FROM store_sales WHERE ss_customer_sk=1"},
        ]
        report = vote_workload(workload, SCHEMA, "store_sales", weights={"date": 3})
        self.assertEqual(report["column_votes"][0]["column"], "ss_sold_date_sk")
        self.assertEqual(report["column_votes"][0]["vote_score"], 12)
        excluded = vote_workload(workload, SCHEMA, "store_sales", weights={"date": 0})
        self.assertEqual(set(self.columns(excluded)), {"ss_customer_sk"})
        for weights in [[], {"unknown": 1}, {"date": -1}, {"date": float("nan")}, {"date": True}, {"date": 0, "customer": 0}]:
            with self.subTest(weights=weights), self.assertRaises(ValueError):
                vote_workload(workload, SCHEMA, "store_sales", weights=weights)

    def test_pairs_require_cooccurrence_and_include_both_prefix_orders(self):
        report = self.analyze("SELECT ss_amount FROM store_sales WHERE ss_customer_sk=1 AND ss_sold_date_sk=2", top_columns=2)
        pairs = [tuple(item["order_by"]) for item in report["layout_candidates"] if item["kind"] == "ordered_pair"]
        self.assertEqual(set(pairs), {("ss_customer_sk", "ss_sold_date_sk"), ("ss_sold_date_sk", "ss_customer_sk")})
        disjoint = vote_workload([
            {"id": "1", "sql": "SELECT ss_amount FROM store_sales WHERE ss_customer_sk=1"},
            {"id": "2", "sql": "SELECT ss_amount FROM store_sales WHERE ss_sold_date_sk=2"},
        ], SCHEMA, "store_sales")
        self.assertFalse(any(item["kind"] == "ordered_pair" for item in disjoint["layout_candidates"]))
        self.assertEqual(report["layout_candidates"][0]["kind"], "original")
        self.assertIsNone(report["recommended_layout"])

    def test_quoted_case_and_deterministic_output(self):
        sql = 'SELECT "S"."SS_CUSTOMER_SK" FROM "STORE_SALES" AS "S" WHERE "S"."SS_CUSTOMER_SK"=1'
        first = self.analyze(sql)
        self.assertEqual(self.columns(first)["ss_customer_sk"]["vote_score"], 4)
        self.assertEqual(first, self.analyze(sql))

    def test_literals_do_not_become_column_references(self):
        report = self.analyze("SELECT 'ss_customer_sk = 1' AS note FROM store_sales")
        self.assertEqual(report["column_votes"], [])


class VoteIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.database = self.root / "fixture.duckdb"
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("CREATE TABLE store_sales (ss_customer_sk INTEGER, ss_amount INTEGER)")
            connection.execute("INSERT INTO store_sales VALUES (1,2)")
            connection.execute("CREATE VIEW sales_view AS SELECT * FROM store_sales")
        self.run = self.root / "run"
        prepare(self.run, self.database, [{"id": "1", "sql": "SELECT ss_amount FROM store_sales WHERE ss_customer_sk=1"}], {
            "threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
            "startup_timeout_seconds": 15, "warmups": 0, "trials": 1, "mode": "coverage",
        }, {"kind": "test_fixture"})

    def test_reads_frozen_inputs_and_does_not_modify_database_or_workload(self):
        database_before = file_hash(self.database)
        manifest_before = file_hash(self.run / "manifest.json")
        output = self.root / "votes"
        report = candidate_vote(self.run, output)
        self.assertEqual(report["analysis_summary"]["qualified_parts"], 1)
        self.assertEqual(report["column_votes"][0]["vote_score"], 4)
        self.assertFalse(report["measured_layouts"])
        self.assertEqual(file_hash(self.database), database_before)
        self.assertEqual(file_hash(self.run / "manifest.json"), manifest_before)
        self.assertTrue((output / "column_votes.csv").is_file())
        self.assertEqual(json.loads((output / "layout_candidates.json").read_text())["recommended_layout"], None)
        with self.assertRaisesRegex(ValueError, "already exists"):
            candidate_vote(self.run, output)

    def test_changed_frozen_sql_or_database_is_rejected(self):
        manifest = json.loads((self.run / "manifest.json").read_text())
        sql_path = self.run / manifest["queries"][0]["path"]
        sql = sql_path.read_bytes()
        sql_path.write_text("SELECT 999")
        with self.assertRaisesRegex(IntegrityError, "Frozen SQL changed"):
            candidate_vote(self.run, self.root / "bad-sql")
        sql_path.write_bytes(sql)
        with duckdb.connect(str(self.database)) as connection:
            connection.execute("INSERT INTO store_sales VALUES (2,3)")
        with self.assertRaisesRegex(IntegrityError, "Database fingerprint"):
            candidate_vote(self.run, self.root / "bad-database")

    def test_view_is_not_proposed_as_a_physical_table_to_sort(self):
        with self.assertRaisesRegex(ValueError, "Target table not found"):
            candidate_vote(self.run, self.root / "view", table="sales_view")


if __name__ == "__main__":
    unittest.main()
