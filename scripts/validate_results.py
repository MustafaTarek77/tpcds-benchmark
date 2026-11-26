"""Compare retrieved query values between two immutable layouts, outside timed runs."""

import argparse
import ctypes
import datetime
import decimal
import json
import math
import multiprocessing
import os
import signal
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

from recoverable.runner import database_identity, load_run
from recoverable.storage import IntegrityError, atomic_json, digest, file_hash


def scalar(value):
    if isinstance(value, decimal.Decimal):
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return {"decimal": "0" if text in {"-0", "+0"} else text}
    if isinstance(value, (datetime.date, datetime.time, datetime.datetime)):
        return {"datetime": value.isoformat()}
    if isinstance(value, bytes):
        return {"bytes": value.hex()}
    if isinstance(value, float) and not math.isfinite(value):
        return {"float": repr(value)}
    return value


def compare_values(left, right, relative=1e-6, absolute=1e-8):
    if left["columns"] != right["columns"]:
        return {"equal": False, "reason": "Column names/types differ"}
    if len(left["rows"]) != len(right["rows"]):
        return {"equal": False, "reason": "Output row counts differ"}

    def groups(rows):
        result = defaultdict(list)
        for row in rows:
            key = [({"approximate_float": True} if isinstance(value, float) else value) for value in row]
            result[json.dumps(key, sort_keys=True)].append(tuple(value for value in row if isinstance(value, float)))
        return result

    a, b = groups(left["rows"]), groups(right["rows"])
    if set(a) != set(b) or any(len(values) != len(b[key]) for key, values in a.items()):
        return {"equal": False, "reason": "Exact values or duplicate multiplicities differ"}
    for key, values in a.items():
        others = b[key]
        if not values[0]:
            continue
        if Counter(values) == Counter(others):
            continue
        if len(values) > 500:
            raise ValueError("Floating result group exceeds validation matching limit")
        # Augmenting paths give a one-to-one matching even where tolerances overlap.
        adjacency = [[index for index, other in enumerate(others)
                      if all(math.isclose(x, y, rel_tol=relative, abs_tol=absolute) for x, y in zip(row, other))]
                     for row in values]
        matched = {}

        def augment(index, seen):
            for target in adjacency[index]:
                if target not in seen:
                    seen.add(target)
                    if target not in matched or augment(matched[target], seen):
                        matched[target] = index
                        return True
            return False

        if any(not augment(index, set()) for index in range(len(values))):
            return {"equal": False, "reason": "Floating values differ beyond declared tolerances"}
    return {"equal": True, "reason": "Unordered values and multiplicities agree within numeric tolerances"}


def deterministic_variant(sql, columns):
    from benchbox._vendor import sqlglot
    from benchbox._vendor.sqlglot import exp

    tree = sqlglot.parse_one(sql, read="duckdb")
    if tree.args.get("limit") is None or tree.args.get("order") is None:
        return None
    tree.args["order"].set("expressions", [*tree.args["order"].expressions,
        *[exp.Ordered(this=exp.Literal.number(index), nulls_first=False) for index in range(1, columns + 1)]])
    return tree.sql(dialect="duckdb")


def reader_main(pipe, database, settings, parent_pid):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if sys.platform == "linux":
        if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent_pid:
            return
    try:
        with duckdb.connect(database, read_only=True, config=settings) as connection:
            pipe.send({"status": "READY"})
            while True:
                request = pipe.recv()
                if request is None:
                    return
                try:
                    cursor = connection.execute(request["sql"])
                    columns = [(item[0], str(item[1])) for item in cursor.description]
                    rows = []
                    while batch := cursor.fetchmany(8192):
                        rows.extend([[scalar(value) for value in row] for row in batch])
                        if len(rows) > request["max_rows"]:
                            raise ValueError("Result exceeds validation row limit")
                    atomic_json(Path(request["path"]), {"columns": columns, "rows": rows})
                    pipe.send({"status": "SUCCESS", "rows": len(rows)})
                except Exception as error:
                    pipe.send({"status": "ERROR", "error": f"{type(error).__name__}: {error}"})
    except (EOFError, BrokenPipeError):
        pass
    except Exception as error:
        try:
            pipe.send({"status": "ERROR", "error": str(error)})
        except (EOFError, BrokenPipeError):
            pass


class Reader:
    def __init__(self, database, settings):
        context = multiprocessing.get_context("spawn")
        self.pipe, child = context.Pipe()
        self.process = context.Process(target=reader_main, args=(child, database, settings, os.getpid()), daemon=True)
        self.process.start()
        child.close()
        if not self.pipe.poll(20) or self.pipe.recv()["status"] != "READY":
            self.close()
            raise RuntimeError("Validation reader failed to start")

    def execute(self, sql, path, timeout, max_rows):
        try:
            self.pipe.send({"sql": sql, "path": str(path), "max_rows": max_rows})
            if not self.pipe.poll(timeout):
                self.close()
                return {"status": "TIMEOUT"}
            return self.pipe.recv()
        except (EOFError, OSError):
            self.close()
            return {"status": "WORKER_CRASH"}

    def close(self):
        if self.process.is_alive():
            try:
                self.pipe.send(None)
            except (EOFError, OSError):
                pass
            self.process.join(.2)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(2)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(2)
        self.pipe.close()


def validate(run_dir, original, candidate, output_dir, threads=4, memory_limit="4GB", timeout=60):
    output_dir = Path(output_dir).resolve()
    if output_dir.exists():
        raise ValueError("Use a new validation output directory")
    run_dir = Path(run_dir).resolve(strict=True)
    if output_dir.is_relative_to(run_dir):
        raise ValueError("Keep validation outside the frozen run")
    manifest, _, queries = load_run(run_dir, verify_runtime=False)
    identities = {"original": database_identity(original), "candidate": database_identity(candidate)}
    output_dir.mkdir(parents=True)
    (output_dir / "values").mkdir()
    settings = {"threads": threads, "memory_limit": memory_limit}
    readers = {}
    results = []

    def retrieve(name, sql, path):
        if name not in readers:
            readers[name] = Reader(identities[name]["path"], settings)
        response = readers[name].execute(sql, path, timeout, 1000000)
        if response["status"] != "SUCCESS":
            readers[name].close()
            del readers[name]
        return response

    try:
        for query in manifest["queries"]:
            qid = query["id"]
            files = {name: output_dir / "values" / f"{qid}-{name}.json" for name in identities}
            outcomes = {name: retrieve(name, queries[qid], path) for name, path in files.items()}
            row = {"query_id": qid, "sql_sha256": query["sha256"], "retrieval": outcomes}
            if all(value["status"] == "SUCCESS" for value in outcomes.values()):
                values = {name: json.loads(path.read_text()) for name, path in files.items()}
                comparison = compare_values(values["original"], values["candidate"])
                row.update(raw_comparison=comparison, status="PASS" if comparison["equal"] else "MISMATCH")
                if not comparison["equal"]:
                    canonical = deterministic_variant(queries[qid], len(values["original"]["columns"]))
                    if canonical:
                        sql_path = output_dir / "values" / f"{qid}-validation-only.sql"
                        sql_path.write_text(canonical)
                        extra = {name: output_dir / "values" / f"{qid}-{name}-canonical.json" for name in identities}
                        responses = {name: retrieve(name, canonical, path) for name, path in extra.items()}
                        row["canonical_retrieval"] = responses
                        row["validation_only_sql_sha256"] = file_hash(sql_path)
                        if all(value["status"] == "SUCCESS" for value in responses.values()):
                            compared = compare_values(json.loads(extra["original"].read_text()), json.loads(extra["candidate"].read_text()))
                            row["canonical_comparison"] = compared
                            if compared["equal"]:
                                row["status"] = "PASS_DETERMINISTIC_VARIANT"
            else:
                row["status"] = "ERROR"
            results.append(row)
            atomic_json(output_dir / "progress.json", results)
            print(f"Values {qid}: {row['status']}", flush=True)
    finally:
        for reader in readers.values():
            reader.close()
    for name, identity in identities.items():
        if database_identity(identity["path"]) != identity:
            raise IntegrityError(f"{name} database changed during validation")
    load_run(run_dir, verify_runtime=False)
    summary = {"source_manifest_sha256": digest(manifest), "databases": identities,
               "settings": settings, "relative_float_tolerance": 1e-6, "absolute_float_tolerance": 1e-8,
               "code_sha256": file_hash(__file__), "queries": results,
               "all_checked": len(results) == len(manifest["queries"]),
               "all_passed": all(row["status"] in {"PASS", "PASS_DETERMINISTIC_VARIANT"} for row in results),
               "scope": "Same-engine layout value equivalence; not an independent official answer oracle",
               "tie_policy": "Raw values compared as bags; if needed, validation-only root ORDER BY appends all output ordinals before LIMIT. Benchmark SQL remains unchanged."}
    atomic_json(output_dir / "validation.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    result = validate(args.run_dir, args.original, args.candidate, args.output_dir)
    return 0 if result["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
