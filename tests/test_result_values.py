import json
import sys
import tempfile
import unittest
import decimal
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from validate_results import compare_values, deterministic_variant, scalar, validate
from recoverable.runner import prepare
from recoverable.storage import file_hash


class ValueTests(unittest.TestCase):
    def table(self, rows):
        return {"columns": [["x", "DOUBLE"], ["y", "VARCHAR"]], "rows": rows}

    def test_bag_values_duplicates_nulls_and_float_tolerance(self):
        a = self.table([[1., None], [2., "x"], [1., None]])
        b = self.table([[1.00000001, None], [1., None], [2., "x"]])
        self.assertTrue(compare_values(a, b)["equal"])
        b["rows"][1] = [2., "x"]
        self.assertFalse(compare_values(a, b)["equal"])

    def test_augmenting_match_handles_overlapping_tolerances(self):
        a = self.table([[0., "x"], [.1, "x"]])
        b = self.table([[.05, "x"], [-.05, "x"]])
        self.assertTrue(compare_values(a, b, relative=0, absolute=.06)["equal"])

    def test_large_float_difference_and_changed_schema_fail(self):
        a, b = self.table([[1., "x"]]), self.table([[1.1, "x"]])
        self.assertFalse(compare_values(a, b)["equal"])
        b["columns"][0][1] = "INTEGER"
        self.assertFalse(compare_values(a, b)["equal"])

    def test_decimal_serialization_never_rounds_at_python_context_precision(self):
        value = decimal.Decimal("12345678901234567890123456789012345.67")
        self.assertEqual(scalar(value), {"decimal": "12345678901234567890123456789012345.67"})

    def test_deterministic_variant_only_for_top_level_ordered_limit(self):
        sql = "SELECT k,v FROM t ORDER BY k LIMIT 1"
        variant = deterministic_variant(sql, 2)
        with duckdb.connect() as c:
            c.execute("CREATE TABLE t(k INTEGER,v INTEGER); INSERT INTO t VALUES(1,2),(1,1)")
            self.assertEqual(c.execute(variant).fetchall(), [(1, 1)])
        self.assertIsNone(deterministic_variant("SELECT 1", 1))

    def test_real_results_are_retrieved_and_source_immutable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original, candidate = root / "a.duckdb", root / "b.duckdb"
            for path, order in [(original, "DESC"), (candidate, "ASC")]:
                with duckdb.connect(str(path)) as c:
                    c.execute(f"CREATE TABLE t AS SELECT i%2 AS k,i AS v FROM range(4) x(i) ORDER BY i {order}")
            before = file_hash(original)
            settings = {"threads": 1, "memory_limit": "128MB", "timeout_seconds": 5,
                        "startup_timeout_seconds": 15, "warmups": 0, "trials": 1, "mode": "coverage"}
            run = root / "run"
            prepare(run, original, [{"id": "q", "sql": "SELECT * FROM t"}], settings, {"kind": "fixture"})
            result = validate(run, original, candidate, root / "validation", threads=1, memory_limit="128MB")
            self.assertTrue(result["all_passed"])
            self.assertEqual(file_hash(original), before)
            self.assertEqual(len(json.loads((root / "validation" / "values" / "q-original.json").read_text())["rows"]), 4)


if __name__ == "__main__":
    unittest.main()
