import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import duckdb
import zstandard

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from final_experiments import capacity, independent_fact_check
from recoverable.runner import database_identity


class FinalExperimentTests(unittest.TestCase):
    def test_capacity_stops_at_first_failed_budget_and_preserves_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            def generated(scale, directory, data_dir, budget):
                directory.mkdir()
                return {"success": scale == 10, "database": {"path": "fixture", "bytes": 100}, "budget_seconds": budget}
            with patch("final_experiments.generation", side_effect=generated), \
                 patch("final_experiments.command", return_value={"exit_code": 0}), \
                 patch("final_experiments.shutil.disk_usage", return_value=SimpleNamespace(free=10**12)):
                report = capacity(Path(temporary) / "capacity", budget=600)
            self.assertEqual(report["reference_scale"], 10)
            self.assertEqual([probe["scale"] for probe in report["probes"]], [10, 20])
            self.assertEqual([probe["feasible"] for probe in report["probes"]], [True, False])

    def test_independent_raw_parser_checks_exact_money_nulls_and_duplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "warehouse.duckdb"
            with duckdb.connect(str(database)) as connection:
                connection.execute("CREATE TABLE store_sales(ss_quantity INT, ss_net_paid DECIMAL(9,2))")
                connection.execute("INSERT INTO store_sales VALUES(3,1.25),(3,1.25),(NULL,-0.01)")
            records = []
            for quantity, paid in [("3", "1.25"), ("3", "1.25"), ("", "-0.01")]:
                fields = [""] * 23
                fields[10], fields[20] = quantity, paid
                records.append("|".join(fields) + ("|\n" if quantity else "\n"))
            path = root / "store_sales_1_1.dat.zst"
            path.write_bytes(zstandard.ZstdCompressor().compress("".join(records).encode()))
            dataset = {"database": database_identity(database), "data_dir": str(root)}
            result = independent_fact_check(dataset, root / "check.json")
            self.assertTrue(result["equal"])
            self.assertEqual(result["python"], [3, 6, 249])
            with duckdb.connect(str(database)) as connection:
                connection.execute("UPDATE store_sales SET ss_quantity=4 WHERE ss_quantity=3")
            dataset["database"] = database_identity(database)
            with self.assertRaisesRegex(ValueError, "aggregate check failed"):
                independent_fact_check(dataset, root / "bad.json")


if __name__ == "__main__":
    unittest.main()
