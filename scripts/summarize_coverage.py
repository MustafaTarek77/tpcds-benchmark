"""Summarize a saved BenchBox SF1 coverage run without executing queries."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path


MULTIPART = {14, 23, 24, 39}


def read_json(path):
    return json.loads(path.read_text())


def write_csv(path, rows):
    with path.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def query_order(query_id):
    match = re.fullmatch(r"(\d+)([ab]?)", query_id)
    if match is None:
        raise ValueError(f"Unexpected query ID: {query_id}")
    return int(match[1]), match[2]


def records_by_id(records, run_type):
    selected = [record for record in records if record["run_type"] == run_type]
    result = {record["id"]: record for record in selected}
    if len(result) != len(selected):
        raise ValueError("This report expects exactly one iteration of each run type")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output-prefix", type=Path, required=True)
    args = parser.parse_args()
    results = sorted((args.run_dir / "results").glob("*.json"))
    if len(results) != 1:
        raise ValueError("Use an isolated run directory containing exactly one native JSON result")
    source = results[0]
    result = read_json(source)
    if result["result_schema_version"] != "2.4":
        raise ValueError("Only the audited BenchBox result schema 2.4 is supported")
    environment = read_json(args.run_dir / "environment.json")
    completion = read_json(args.run_dir / "completion.json")
    measured = records_by_id(result["queries"], "measurement")
    warmup = records_by_id(result["queries"], "warmup")
    expected = {
        f"{query_id}{part}"
        for query_id in range(1, 100)
        for part in (["a", "b"] if query_id in MULTIPART else [""])
    }
    unexpected = (set(measured) | set(warmup)) - expected
    if unexpected:
        raise ValueError(f"Unexpected query parts: {sorted(unexpected)}")

    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    rows = []
    for query_id in sorted(expected, key=query_order):
        record = measured.get(query_id, {})
        rows.append({
            "query_id": query_id,
            "template_id": query_order(query_id)[0],
            "warmup_status": warmup.get(query_id, {}).get("status", "NOT_RUN"),
            "measurement_status": record.get("status", "NOT_RUN"),
            "elapsed_ms": record.get("ms", ""),
            "result_rows": record.get("rows", ""),
            "error": record.get("error") or record.get("error_message") or "",
            "source_sha256": source_hash,
        })

    templates = []
    for template_id in range(1, 100):
        parts = [row for row in rows if row["template_id"] == template_id]
        counts = Counter(row["measurement_status"] for row in parts)
        templates.append({
            "template_id": template_id,
            "parts": ",".join(row["query_id"] for row in parts),
            "expected_parts": len(parts),
            "successful_parts": counts["SUCCESS"],
            "missing_parts": counts["NOT_RUN"],
            "status": "SUCCESS" if counts["SUCCESS"] == len(parts) else "INCOMPLETE_OR_FAILED",
            "measurement_total_ms": sum(measured[row["query_id"]]["ms"] for row in parts if row["query_id"] in measured),
        })

    log = (args.run_dir / "console.log").read_text()
    elapsed = datetime.fromisoformat(completion["finished_at"]) - datetime.fromisoformat(environment["started_at"])
    summary = {
        "run_id": args.run_dir.name,
        "upstream_execution_id": result["run"]["id"],
        "purpose": "Execution coverage check, not independently verified answer correctness or final performance evidence",
        "source_result": source.as_posix(),
        "source_sha256": source_hash,
        "upstream_commit": environment["upstream_commit"],
        "scale_factor": result["benchmark"]["scale_factor"],
        "source_database_sha256": environment["source_database_sha256"],
        "expected_template_ids": 99,
        "covered_template_ids": sum(row["status"] == "SUCCESS" for row in templates),
        "expected_parts_per_pass": len(expected),
        "measurement_status_counts": dict(Counter(row["measurement_status"] for row in rows)),
        "warmup_status_counts": dict(Counter(row["warmup_status"] for row in rows)),
        "measurement_iterations": result["run"]["iterations"],
        "executions_recorded": len(result["queries"]),
        "whole_command_wall_seconds": round(elapsed.total_seconds(), 3),
        "measured_query_total_ms": sum(record["ms"] for record in measured.values()),
        "slowest_measured_parts": sorted(measured.values(), key=lambda record: record["ms"], reverse=True)[:10],
        "requested_settings": environment["requested_settings"],
        "command_exit_code": completion["command_exit_code"],
        "whole_run_timed_out": completion["whole_run_timed_out"],
        "per_query_timeout_seconds": environment["per_query_timeout_seconds"],
        "reference_rowcount_checks_skipped_messages": log.count("Row-count validation excluded"),
        "translation_status": result["execution"].get("translation", {}).get("status"),
        "translation_fallback_count": result["execution"].get("translation", {}).get("fallback_count"),
        "dataset_validation": read_json(args.run_dir / "dataset-validation.json"),
        "limitations": [
            "One measured pass; no claims about stable latency or scaling.",
            "Warmup and measurement use distinct upstream stream seeds and may execute different parameters.",
            "Reference-answer row-count checks were skipped for stream-seeded parameters; no independent answer comparison.",
            "Whole-command timeout only; per-query timeouts were not enforced.",
            "Dataset was reused; zero generation/loading timings are skipped phases, not new measurements.",
            "Reported streams=2 identifies warmup/measurement passes, not concurrent execution.",
            "Timings are taken from exported measured records, not console aggregates.",
        ],
    }
    prefix = args.output_prefix
    prefix.parent.mkdir(parents=True, exist_ok=True)
    write_csv(prefix.with_suffix(".csv"), rows)
    write_csv(prefix.parent / f"{prefix.name}-templates.csv", templates)
    prefix.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Template IDs passed: {summary['covered_template_ids']}/99")
    print(f"Measured parts: {summary['measurement_status_counts']}")
    print(f"Warmup parts: {summary['warmup_status_counts']}")


if __name__ == "__main__":
    main()
