"""Prepare and execute recoverable local DuckDB workloads (Linux)."""

import argparse
import json
import math
import sys
from pathlib import Path

from recoverable.runner import execute, load_run, prepare, write_reports
from recoverable.storage import IntegrityError


def generate_queries(selection, seed, scale):
    from benchbox import TPCDS

    ids = list(range(1, 100)) if selection == "all" else [int(value) for value in selection.split(",")]
    if len(set(ids)) != len(ids) or not ids or any(value < 1 or value > 99 for value in ids):
        raise ValueError("Use unique query IDs 1–99 or all")
    benchmark = TPCDS(scale_factor=scale)
    return [
        {"id": f"{query_id}{part}", "sql": benchmark.get_query(
            query_id, seed=seed, scale_factor=scale, dialect="duckdb",
            **({"variant": part} if part else {}),
        )}
        for query_id in ids
        for part in (["a", "b"] if query_id in {14, 23, 24, 39} else [""])
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("prepare", help="Freeze SQL and an immutable manifest; does not execute workload")
    build.add_argument("--run-dir", type=Path, required=True)
    build.add_argument("--database", type=Path, required=True)
    build.add_argument("--workload", type=Path, help="Optional JSON list of {id, sql}; otherwise generate through BenchBox")
    build.add_argument("--queries", default="all", help="Comma-separated TPC-DS IDs or all (default)")
    build.add_argument("--seed", type=int, default=42)
    build.add_argument("--scale", type=float, default=1)
    build.add_argument("--threads", type=int, default=4)
    build.add_argument("--memory-limit", default="4GB")
    build.add_argument("--timeout-seconds", type=float, default=30)
    build.add_argument("--warmups", type=int, default=1)
    build.add_argument("--trials", type=int, default=1)
    build.add_argument("--mode", choices=["coverage", "performance"], default="coverage")
    for name in ("run", "resume", "retry", "status"):
        command = commands.add_parser(name)
        command.add_argument("--run-dir", type=Path, required=True)
        if name == "retry":
            command.add_argument("--queries", help="Frozen query-part IDs, e.g. 14a,14b; default all failed parts")
            command.add_argument("--timeout-seconds", type=float, help="Explicit retry deadline override, preserved per attempt")
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            if not math.isfinite(args.scale) or args.scale <= 0:
                raise ValueError("Scale must be finite and positive")
            if args.workload and args.queries != "all":
                raise ValueError("--queries applies to generated TPC-DS workloads, not --workload files")
            queries = json.loads(args.workload.read_text()) if args.workload else generate_queries(args.queries, args.seed, args.scale)
            settings = {
                "threads": args.threads, "memory_limit": args.memory_limit,
                "timeout_seconds": args.timeout_seconds, "startup_timeout_seconds": 15,
                "warmups": args.warmups, "trials": args.trials, "mode": args.mode,
            }
            source = {"kind": "provided_sql" if args.workload else "benchbox_tpcds", "seed": args.seed, "requested_scale": args.scale}
            manifest = prepare(args.run_dir, args.database, queries, settings, source)
            print(f"Prepared {len(manifest['queries'])} query parts in {args.run_dir}")
            return 0
        if args.command == "status":
            manifest, journal, _ = load_run(args.run_dir, verify_runtime=False)
            report = write_reports(None, manifest, journal)
        else:
            report = execute(
                args.run_dir, args.command,
                retry_queries=args.queries.split(",") if args.command == "retry" and args.queries else None,
                timeout_override=args.timeout_seconds if args.command == "retry" else None,
            )
        print(json.dumps({key: report[key] for key in (
            "run_id", "latest_status_counts", "attempt_status_counts", "attempt_count",
            "worker_segments", "uninterrupted", "eligible_for_uninterrupted_performance_comparison",
        )}, indent=2))
        if args.command != "status" and report["last_invocation_status"] == "INTERRUPTED":
            return 130
        return 0 if args.command == "status" or report["all_tasks_successful"] else 1
    except KeyboardInterrupt:
        print("Interrupted before execution started", file=sys.stderr)
        return 130
    except (IntegrityError, ValueError, OSError, RuntimeError, KeyError, TypeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
