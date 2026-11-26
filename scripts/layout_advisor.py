"""Propose sort keys and build validated, isolated physical-layout candidates."""

import argparse
import csv
import io
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

import duckdb

from advisor.voting import ROLE_WEIGHTS, vote_workload
from advisor.building import build_candidate
from advisor.evaluation import compare_layouts
from advisor.followup import followup
from recoverable.runner import database_identity, load_run
from recoverable.storage import IntegrityError, atomic_bytes, atomic_json, digest, file_hash, sync_directory, utc_now


def candidate_vote(run_dir, output_dir, table="store_sales", weights=None, top_columns=3, max_pairs=2):
    from benchbox.utils.dialect_utils import bundled_sqlglot_runtime_identity

    run_dir = Path(run_dir).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    if output_dir.exists():
        raise ValueError("Output directory already exists; choose a new analysis directory")
    if output_dir.is_relative_to(run_dir / "workload"):
        raise ValueError("Keep advisor output outside the frozen workload directory")
    manifest, _, queries = load_run(run_dir, verify_runtime=False)
    if manifest["database"] != database_identity(manifest["database"]["path"]):
        raise IntegrityError("Database fingerprint differs from the frozen workload manifest")
    schema = {}
    with duckdb.connect(manifest["database"]["path"], read_only=True) as connection:
        columns = connection.execute("""
            SELECT c.table_name, c.column_name, c.data_type
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON c.table_catalog=t.table_catalog AND c.table_schema=t.table_schema
             AND c.table_name=t.table_name
            WHERE c.table_schema='main' AND t.table_type='BASE TABLE'
            ORDER BY c.table_name, c.ordinal_position
        """).fetchall()
        for name, column, dtype in columns:
            schema.setdefault(name.lower(), {})[column.lower()] = dtype
    workload = [{"id": query["id"], "sql": queries[query["id"]]} for query in manifest["queries"]]
    report = vote_workload(workload, schema, table, weights, top_columns, max_pairs)
    code = sorted((Path(__file__).parent / "advisor").glob("*.py")) + [Path(__file__)]
    report["provenance"] = {
        "created_at": utc_now(), "source_run_dir": str(run_dir),
        "source_manifest_sha256": digest(manifest), "database": manifest["database"],
        "queries": manifest["queries"], "parser": bundled_sqlglot_runtime_identity(),
        "advisor_code_sha256": digest({path.name: file_hash(path) for path in code}),
        "schema_sha256": digest(schema), "read_only_analysis": True,
    }
    statuses = Counter(query["status"] for query in report["query_analysis"])
    report["analysis_summary"] = {
        "query_parts": len(workload), "status_counts": dict(statuses),
        "qualified_parts": sum(count for status, count in statuses.items() if status in {"analyzed", "analyzed_with_limits"}),
        "parts_with_target_signals": sum(bool(query["signals"]) for query in report["query_analysis"]),
        "diagnostic_counts": dict(Counter(item["code"] for query in report["query_analysis"] for item in query["diagnostics"])),
    }
    for index, candidate in enumerate(report["layout_candidates"]):
        candidate["id"] = "original" if index == 0 else f"candidate-{index:02d}"
        candidate["table"] = report["target_table"]
        candidate["direction"] = "ASC"
        candidate["nulls"] = "LAST"
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output_dir.name}.vote-", dir=output_dir.parent) as temporary:
        stage = Path(temporary)
        atomic_json(stage / "candidate_votes.json", report)
        atomic_json(stage / "layout_candidates.json", {
            "phase": "candidate_vote", "measured": False, "recommended_layout": None,
            "source_manifest_sha256": digest(manifest), "candidates": report["layout_candidates"],
        })
        fields = ["rank", "column", "vote_score", "query_part_count", "query_ids", *[f"{role}_queries" for role in ROLE_WEIGHTS]]
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for column in report["column_votes"]:
            writer.writerow({
                **{key: column[key] for key in fields[:4]},
                "query_ids": ";".join(column["query_ids"]),
                **{f"{role}_queries": count for role, count in column["role_query_counts"].items()},
            })
        atomic_bytes(stage / "column_votes.csv", stream.getvalue().encode())
        os.rename(stage, output_dir)
        sync_directory(output_dir.parent)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    vote = commands.add_parser("vote", help="Parse selected SQL and shortlist sort keys for one table")
    vote.add_argument("--run-dir", type=Path, required=True, help="Existing prepared recovery-run folder")
    vote.add_argument("--output-dir", type=Path, required=True)
    vote.add_argument("--table", default="store_sales", help="Physical table in the database's main schema")
    vote.add_argument("--weights", type=Path, help="JSON mapping frozen query-part IDs to nonnegative weights; unspecified IDs default to 1")
    vote.add_argument("--top-columns", type=int, default=3)
    vote.add_argument("--max-pairs", type=int, default=2)
    build = commands.add_parser("build", help="Build and validate one shortlisted layout in a separate database")
    build.add_argument("--votes-dir", type=Path, required=True)
    build.add_argument("--candidate", required=True, help="Candidate ID, including original for a copied control")
    build.add_argument("--output-dir", type=Path, required=True)
    build.add_argument("--memory-limit", default="4GB")
    compare = commands.add_parser("compare", help="Build all candidates, normalize statistics, and benchmark against original")
    compare.add_argument("--votes-dir", type=Path, required=True)
    compare.add_argument("--output-dir", type=Path, required=True)
    compare.add_argument("--rounds", type=int, default=6)
    compare.add_argument("--threads", type=int, default=4)
    compare.add_argument("--memory-limit", default="4GB")
    compare.add_argument("--timeout-seconds", type=float, default=30)
    compare.add_argument("--expected-workload-runs", type=int, default=100)
    compare.add_argument("--seed", type=int, default=42)
    compare.add_argument("--candidates", help="Optional fixed shortlist IDs including original, e.g. original,candidate-04")
    check = commands.add_parser("followup", help="Repeat selected regressions or validate fixed layouts on a new parameter seed")
    check.add_argument("--pilot-dir", type=Path, required=True)
    check.add_argument("--output-dir", type=Path, required=True)
    check.add_argument("--mode", choices=["regression", "holdout"], required=True)
    check.add_argument("--candidate", default="candidate-04")
    check.add_argument("--query-ids", help="Comma-separated frozen part IDs for regression diagnostics")
    check.add_argument("--rounds", type=int)
    check.add_argument("--trials", type=int)
    check.add_argument("--workload-seed", type=int, default=123)
    check.add_argument("--allow-platform-change", action="store_true", help="Record an OS/platform-only change; software and runner changes remain rejected")
    args = parser.parse_args(argv)
    try:
        if args.command == "followup":
            report = followup(args.pilot_dir, args.output_dir, args.mode, args.candidate,
                              args.query_ids.split(",") if args.query_ids else None,
                              args.rounds, args.trials, args.workload_seed,
                              allow_platform_change=args.allow_platform_change)
            print(f"Completed={report['comparison_complete']}; recommendation={report['recommended_layout']}")
            print(f"Evidence: {args.output_dir / 'followup.json'}")
            return 0 if report["comparison_complete"] else 1
        if args.command == "compare":
            report = compare_layouts(args.votes_dir, args.output_dir, args.rounds, args.threads,
                                     args.memory_limit, args.timeout_seconds, args.expected_workload_runs, args.seed,
                                     args.candidates.split(",") if args.candidates else None)
            for layout in report["layouts"]:
                median = layout['median_weighted_ms']
                print(f"{layout['id']}: median weighted workload {median} ms; eligible={layout['eligible']}; {layout['rejection_reasons']}")
            print(f"Pilot recommendation: {report['recommended_layout']}; evidence: {args.output_dir / 'comparison.json'}")
            return 0 if report["comparison_complete"] else 1
        if args.command == "build":
            print(f"Building {args.candidate}; copying, sorting and checking table equality...", flush=True)
            report = build_candidate(args.votes_dir, args.candidate, args.output_dir, args.memory_limit)
            print(f"Validated {report['validation']['target_bag']['candidate_rows']:,} target rows; schema preserved.")
            print(f"Database: {report['database']['path']}")
            print(f"Evidence: {args.output_dir / 'build.json'}; no benchmark timing or winner yet.")
            return 0
        weights = json.loads(args.weights.read_text()) if args.weights else None
        report = candidate_vote(args.run_dir, args.output_dir, args.table, weights, args.top_columns, args.max_pairs)
        print(f"Target: {report['target_table']}; qualified {report['analysis_summary']['qualified_parts']}/{report['analysis_summary']['query_parts']} query parts")
        for column in report["column_votes"][:args.top_columns]:
            print(f"  {column['rank']}. {column['column']}: {column['vote_score']:g} votes from {column['query_part_count']} parts")
        print(f"Shortlisted {len(report['layout_candidates'])} layouts including the original. No layouts were built or benchmarked.")
        print(f"Evidence: {args.output_dir / 'candidate_votes.json'}")
        return 0 if report["analysis_summary"]["qualified_parts"] else 1
    except KeyboardInterrupt:
        print("Comparison interrupted; raw attempts preserved. Use a fresh directory for a new comparison.", file=sys.stderr)
        return 130
    except (IntegrityError, ValueError, OSError, KeyError, TypeError, RuntimeError, duckdb.Error) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
