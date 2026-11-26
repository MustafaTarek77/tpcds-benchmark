"""Controlled warm-workload comparisons using the durable benchmark runner."""

import csv
import io
import json
import math
import random
import re
import shutil
import statistics
import time
from pathlib import Path

import duckdb

from .building import build_candidate, identifier
from recoverable.runner import (
    attempts, database_identity, execute, load_run, prepare, runtime_identity,
    validate_settings, write_reports,
)
from recoverable.storage import IntegrityError, atomic_bytes, atomic_json, digest, file_hash, utc_now


def round_orders(ids, rounds, seed):
    """Rotate a seeded permutation; each complete block balances every position."""
    base = list(ids)
    random.Random(seed).shuffle(base)
    return [base[index % len(base):] + base[:index % len(base)] for index in range(rounds)]


def summarize(samples, builds, weights, rounds, expected_runs=100, minimum_gain=.05,
              regression_ratio=.25, regression_ms=2):
    """Fail closed on incomplete runs. Small medians are protected by an absolute floor."""
    ids = list(builds)
    if "original" not in ids:
        raise ValueError("A copied original is required")
    query_ids = list(weights)
    grouped = {}
    issues = {candidate: [] for candidate in ids}
    for sample in samples:
        key = (sample["candidate"], sample["round"])
        if key in grouped:
            raise IntegrityError("Duplicate candidate/round result")
        grouped[key] = sample
    if set(grouped) - {(candidate, trial) for candidate in ids for trial in range(1, rounds + 1)}:
        raise IntegrityError("Unexpected candidate/round result")
    per_query = {}
    totals = {}
    result_counts = {candidate: {} for candidate in ids}
    for candidate in ids:
        elapsed = {query: [] for query in query_ids}
        totals[candidate] = []
        for trial in range(1, rounds + 1):
            sample = grouped.get((candidate, trial))
            if not sample or not sample["eligible"]:
                issues[candidate].append(f"Round {trial} missing or not uninterrupted")
                continue
            records = sample["measurements"]
            if len(records) != len(query_ids) or {row["query_id"] for row in records} != set(query_ids):
                issues[candidate].append(f"Round {trial} has incomplete query coverage")
                continue
            if any(row["status"] != "SUCCESS" or row["elapsed_ms"] is None
                   or not math.isfinite(row["elapsed_ms"]) or row["elapsed_ms"] <= 0 for row in records):
                issues[candidate].append(f"Round {trial} has failed or invalid measurements")
                continue
            for row in records:
                elapsed[row["query_id"]].append(row["elapsed_ms"])
                result_counts[candidate].setdefault(row["query_id"], set()).add(row["rows"])
            totals[candidate].append(sum(weights[row["query_id"]] * row["elapsed_ms"] for row in records))
        per_query[candidate] = {query: statistics.median(values) for query, values in elapsed.items() if len(values) == rounds}
    if any(len(counts) != 1 for counts in result_counts["original"].values()):
        issues["original"].append("Original result row counts vary across rounds")
    for candidate in ids:
        if not issues[candidate] and result_counts[candidate] != result_counts["original"]:
            issues[candidate].append("Result row counts differ from original")
    control_valid = not issues["original"]
    query_comparisons = []
    layouts = []
    baseline_median = statistics.median(totals["original"]) if control_valid else None
    for candidate in ids:
        reasons = list(issues[candidate])
        if not control_valid:
            reasons.append("Original control is incomplete or invalid")
        median = statistics.median(totals[candidate]) if not issues[candidate] else None
        regressions = []
        if control_valid and not issues[candidate]:
            for query in query_ids:
                before, after = per_query["original"][query], per_query[candidate][query]
                severe = weights[query] > 0 and after - before > max(before * regression_ratio, regression_ms)
                if severe:
                    regressions.append(query)
                query_comparisons.append({
                    "candidate": candidate, "query_id": query, "weight": weights[query],
                    "original_median_ms": before, "candidate_median_ms": after,
                    "change_percent": (after / before - 1) * 100, "regression": severe,
                })
        overhead = max(0, builds[candidate]["build_seconds"] - builds["original"]["build_seconds"])
        gain = (1 - median / baseline_median) if median is not None and baseline_median else None
        if candidate != "original":
            if gain is not None and gain < minimum_gain:
                reasons.append("Workload improvement below minimum gain")
            if regressions:
                reasons.append("Per-query regression guardrail exceeded")
            if median is not None and baseline_median is not None and median + overhead * 1000 / expected_runs >= baseline_median:
                reasons.append("Build overhead does not amortize within expected workload runs")
        saving = baseline_median - median if median is not None and baseline_median else 0
        layouts.append({
            "id": candidate, "order_by": builds[candidate]["order_by"],
            "valid_rounds": len(totals[candidate]), "round_weighted_ms": totals[candidate],
            "median_weighted_ms": median,
            "min_weighted_ms": min(totals[candidate]) if totals[candidate] else None,
            "max_weighted_ms": max(totals[candidate]) if totals[candidate] else None,
            "runtime_improvement_percent": gain * 100 if gain is not None else None,
            "incremental_build_seconds": overhead,
            "break_even_workload_runs": math.ceil(overhead * 1000 / saving) if saving > 0 else None,
            "amortized_ms_per_workload": median + overhead * 1000 / expected_runs if median is not None else None,
            "database_bytes": builds[candidate]["database_bytes"],
            "regressed_query_ids": regressions, "eligible": not reasons, "rejection_reasons": reasons,
        })
    eligible = [layout for layout in layouts if layout["eligible"]]
    complete = all(not value for value in issues.values())
    winner = min(eligible, key=lambda layout: (layout["amortized_ms_per_workload"], layout["id"])) if eligible and complete else None
    return {
        "measured": True, "comparison_complete": complete,
        "recommended_layout": winner["id"] if winner else None,
        "recommendation_scope": "Pilot for this frozen workload, database scale, machine and warm-cache protocol only",
        "policy": {"expected_workload_runs": expected_runs, "minimum_runtime_gain": minimum_gain,
                   "max_query_regression_ratio": regression_ratio, "query_regression_absolute_floor_ms": regression_ms,
                   "selection": "Minimize median weighted round time plus incremental build cost / expected runs; retain original unless all guardrails pass"},
        "layouts": layouts, "query_comparisons": query_comparisons,
    }


def compare_layouts(votes_dir, output_dir, rounds=6, threads=4, memory_limit="4GB",
                    timeout_seconds=30, expected_runs=100, seed=42, candidate_ids=None):
    if rounds < 3 or rounds > 100 or expected_runs < 1:
        raise ValueError("Use 3–100 rounds and at least one expected workload run")
    settings = {"threads": threads, "memory_limit": memory_limit, "timeout_seconds": timeout_seconds,
                "startup_timeout_seconds": 15, "warmups": 1, "trials": 1, "mode": "performance"}
    validate_settings(settings)
    votes_dir = Path(votes_dir).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    if output_dir.exists():
        raise ValueError("Output directory already exists; use a fresh comparison directory")
    vote = json.loads((votes_dir / "candidate_votes.json").read_text())
    shortlist = json.loads((votes_dir / "layout_candidates.json").read_text())
    source_run = Path(vote["provenance"]["source_run_dir"]).resolve(strict=True)
    if output_dir.is_relative_to(source_run) or output_dir.is_relative_to(votes_dir):
        raise ValueError("Keep comparison output outside source run and vote directories")
    manifest, _, sql = load_run(source_run)
    if shortlist["candidates"] != vote["layout_candidates"] or digest(manifest) != shortlist["source_manifest_sha256"]:
        raise IntegrityError("Shortlist or manifest differs from the vote report")
    candidates = shortlist["candidates"]
    if candidate_ids is not None:
        available = {candidate["id"] for candidate in candidates}
        if not candidate_ids or len(set(candidate_ids)) != len(candidate_ids) or "original" not in candidate_ids or not set(candidate_ids) <= available:
            raise ValueError("Candidate selection must include original and unique known shortlist IDs")
        candidates = [candidate for candidate in candidates if candidate["id"] in candidate_ids]
    ids = [candidate["id"] for candidate in candidates]
    # IDs become directory components; refuse edited unsafe shortlists.
    if len(ids) != len(set(ids)) or "original" not in ids or any(
        not isinstance(item, str) or not re.fullmatch(r"original|candidate-[0-9]+", item) for item in ids
    ):
        raise ValueError("Invalid candidate IDs")
    weights = vote["scoring"]["query_weights"]
    if set(weights) != set(sql) or any(isinstance(value, bool) or not isinstance(value, (int, float))
        or not math.isfinite(value) or value < 0 for value in weights.values()) or not any(weights.values()):
        raise ValueError("Invalid workload weights")
    orders = round_orders(ids, rounds, seed)
    code = sorted(Path(__file__).parent.glob("*.py")) + [Path(__file__).parent.parent / "layout_advisor.py"]
    plan = {
        "phase": "layout_comparison", "status": "RUNNING", "created_at": utc_now(),
        "source_manifest_sha256": digest(manifest), "source_run_dir": str(source_run),
        "vote_report_sha256": file_hash(votes_dir / "candidate_votes.json"),
        "runtime": runtime_identity(), "comparison_code_sha256": digest({path.name: file_hash(path) for path in code}),
        "settings": settings, "round_orders": orders, "query_weights": weights,
        "expected_workload_runs": expected_runs, "seed": seed,
        "selected_candidate_ids": ids,
        "statistics_policy": "ANALYZE every physical table on a separate measurement copy for every layout, including original",
        "cache_policy": "One full workload warmup per fresh worker, then one measured pass; no OS cache flush",
        "limitations": ["Warm-cache pilot, not statistical proof or official TPC-DS results",
                        "No transfer claim to other scales or held-out parameters",
                        "Target bag equality checked during build; result values are not compared and official answers remain unvalidated",
                        "Copied/rebuilt file sizes retain allocator history",
                        "Per-query medians and 5% gain floor do not establish statistical significance"],
    }
    output_dir.mkdir(parents=True)
    atomic_json(output_dir / "plan.json", plan)
    builds, samples = {}, []
    try:
        snapshot = output_dir / "code-snapshot"
        snapshot.mkdir()
        for path in code:
            shutil.copyfile(path, snapshot / path.name)
        if digest({path.name: file_hash(snapshot / path.name) for path in code}) != plan["comparison_code_sha256"]:
            raise IntegrityError("Advisor code changed while freezing experiment provenance")
        for candidate in candidates:
            name = candidate["id"]
            print(f"Constructing and validating {name} ({candidate['order_by'] or 'original'})", flush=True)
            built = build_candidate(votes_dir, name, output_dir / "builds" / name, memory_limit)
            normalized_dir = output_dir / "measurement-databases" / name
            normalized_dir.mkdir(parents=True)
            database = normalized_dir / "layout.duckdb"
            start = time.perf_counter()
            shutil.copyfile(built["database"]["path"], database)
            if file_hash(database) != built["database"]["sha256"]:
                raise IntegrityError("Measurement copy hash differs from validated build")
            with duckdb.connect(str(database)) as connection:
                connection.execute("SET threads=?", [threads])
                connection.execute("SET memory_limit=?", [memory_limit])
                tables = connection.execute("SELECT schema_name,table_name FROM duckdb_tables() WHERE NOT internal AND NOT temporary ORDER BY 1,2").fetchall()
                for schema, table in tables:
                    connection.execute(f"ANALYZE {identifier(schema)}.{identifier(table)}")
                connection.execute("CHECKPOINT")
            identity = database_identity(database)
            builds[name] = {
                "order_by": candidate["order_by"], "build_seconds": built["timings_seconds"]["total"] + time.perf_counter() - start,
                "construction_seconds": built["timings_seconds"], "normalization_seconds": time.perf_counter() - start,
                "database_bytes": identity["bytes"], "database": identity,
                "build_report_sha256": file_hash(output_dir / "builds" / name / "build.json"),
            }
            atomic_json(normalized_dir / "metadata.json", builds[name])
        atomic_json(output_dir / "builds.json", builds)
        for trial, order in enumerate(orders, 1):
            for name in order:
                run_dir = output_dir / "runs" / f"round-{trial:02d}" / name
                print(f"Round {trial}/{rounds}: {name}", flush=True)
                frozen = [{"id": query["id"], "sql": sql[query["id"]]} for query in manifest["queries"]]
                prepared = prepare(run_dir, builds[name]["database"]["path"], frozen, settings,
                                   {"kind": "advisor_frozen_copy", "source_manifest_sha256": digest(manifest),
                                    "original_workload_source": manifest["workload_source"]})
                if prepared["database"] != builds[name]["database"]:
                    raise IntegrityError("Measurement database changed since statistics normalization")
                execute(run_dir, "run")
                current, journal, _ = load_run(run_dir)
                report = write_reports(None, current, journal)
                samples.append({"candidate": name, "round": trial, "run_dir": str(run_dir),
                                "eligible": report["eligible_for_uninterrupted_performance_comparison"],
                                "journal_sha256": file_hash(run_dir / "attempts.jsonl"),
                                "measurements": [row for row in attempts(journal) if row["phase"] == "measurement"]})
                atomic_json(output_dir / "samples.json", samples)
                if report["last_invocation_status"] == "INTERRUPTED":
                    raise KeyboardInterrupt
        result = summarize(samples, builds, weights, rounds, expected_runs)
        plan["status"] = "COMPLETED" if result["comparison_complete"] else "INCOMPLETE"
        result["provenance"] = dict(plan)
        result["builds"] = builds
        result["finished_at"] = utc_now()
        atomic_json(output_dir / "comparison.json", result)
        stream = io.StringIO()
        fields = ["candidate", "query_id", "weight", "original_median_ms", "candidate_median_ms", "change_percent", "regression"]
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(result["query_comparisons"])
        atomic_bytes(output_dir / "query_comparison.csv", stream.getvalue().encode())
        atomic_json(output_dir / "plan.json", plan)
        return result
    except BaseException:
        plan["status"] = "INTERRUPTED_OR_ERROR"
        atomic_json(output_dir / "plan.json", plan)
        raise
