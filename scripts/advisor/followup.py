"""Fixed-layout regression diagnostics and held-out parameter validation."""

import csv
import io
import json
import math
import re
import shutil
import statistics
from pathlib import Path

from .evaluation import round_orders, summarize
from recoverable.runner import attempts, database_identity, execute, load_run, prepare, runtime_identity, write_reports
from recoverable.storage import IntegrityError, atomic_bytes, atomic_json, digest, file_hash, utc_now


def regression_summary(samples, candidate, query_ids, rounds, trials, policy):
    """Use paired block medians, so repeats in one connection are not independent blocks."""
    grouped = {}
    issues = []
    for sample in samples:
        key = (sample["candidate"], sample["round"])
        if key in grouped or key[0] not in {"original", candidate} or not 1 <= key[1] <= rounds:
            raise IntegrityError("Unexpected or duplicate diagnostic block")
        grouped[key] = sample
    medians, counts = {}, {}
    for name in ("original", candidate):
        for block in range(1, rounds + 1):
            sample = grouped.get((name, block))
            if not sample or not sample["eligible"]:
                issues.append(f"{name} block {block}: missing or not uninterrupted")
                continue
            rows = sample["measurements"]
            expected = {(query, trial) for query in query_ids for trial in range(1, trials + 1)}
            if len(rows) != len(expected) or {(row["query_id"], row["trial"]) for row in rows} != expected:
                issues.append(f"{name} block {block}: incomplete measurement slots")
                continue
            if any(row["status"] != "SUCCESS" or row["elapsed_ms"] is None or not math.isfinite(row["elapsed_ms"])
                   or row["elapsed_ms"] <= 0 or row["rows"] is None for row in rows):
                issues.append(f"{name} block {block}: failed/invalid measurement")
                continue
            for query in query_ids:
                selected = [row for row in rows if row["query_id"] == query]
                medians[name, block, query] = statistics.median(row["elapsed_ms"] for row in selected)
                counts.setdefault(query, set()).update(row["rows"] for row in selected)
    if any(len(value) != 1 for value in counts.values()):
        issues.append("Output row counts differ across layouts or repetitions")
    comparisons = []
    complete = not issues
    if complete:
        ratio = policy["max_query_regression_ratio"]
        floor = policy["query_regression_absolute_floor_ms"]
        for query in query_ids:
            before = [medians["original", block, query] for block in range(1, rounds + 1)]
            after = [medians[candidate, block, query] for block in range(1, rounds + 1)]
            original, changed = statistics.median(before), statistics.median(after)
            hits = sum(b - a > max(a * ratio, floor) for a, b in zip(before, after))
            aggregate = changed - original > max(original * ratio, floor)
            label = "reproduced" if aggregate and hits / rounds >= .8 else (
                "not_reproduced" if not aggregate and hits / rounds <= .2 else "inconclusive")
            comparisons.append({
                "query_id": query, "original_median_ms": original, "candidate_median_ms": changed,
                "change_percent": (changed / original - 1) * 100,
                "original_block_medians_ms": before, "candidate_block_medians_ms": after,
                "median_paired_delta_ms": statistics.median(b - a for a, b in zip(before, after)),
                "regression": aggregate, "regressed_blocks": hits, "paired_blocks": rounds,
                "repeatability": label,
            })
    return {"measured": True, "comparison_complete": complete, "issues": issues,
            "recommended_layout": None, "query_comparisons": comparisons,
            "scope": "Targeted warm-query diagnostic only; does not replace the full-workload recommendation",
            "repeatability_rule": "Same 25%/2ms gate from the parent policy; reproduced if aggregate gate and >=80% of paired blocks breach it; not reproduced if neither aggregate nor >20% of blocks breach it; otherwise inconclusive. Descriptive, not a significance test."}


def followup(pilot_dir, output_dir, mode, candidate="candidate-04", query_ids=None,
             rounds=None, trials=None, workload_seed=123, order_seed=42, allow_platform_change=False):
    if mode not in {"regression", "holdout"}:
        raise ValueError("Mode must be regression or holdout")
    rounds = (20 if mode == "regression" else 8) if rounds is None else rounds
    trials = (3 if mode == "regression" else 1) if trials is None else trials
    if rounds < 4 or rounds > 100 or rounds % 2 or trials < 1 or (mode == "holdout" and trials != 1):
        raise ValueError("Use 4–100 even paired rounds, positive trials, and exactly one trial for holdout")
    if mode == "holdout" and query_ids is not None:
        raise ValueError("Holdout must use the complete parent workload")
    pilot_dir = Path(pilot_dir).resolve(strict=True)
    output_dir = Path(output_dir).resolve()
    if output_dir.exists() or output_dir.is_relative_to(pilot_dir):
        raise ValueError("Choose a fresh output directory outside the parent pilot")
    parent_path = pilot_dir / "comparison.json"
    parent = json.loads(parent_path.read_text())
    if not parent["comparison_complete"] or parent["provenance"]["status"] != "COMPLETED":
        raise IntegrityError("A complete parent pilot is required")
    if candidate == "original" or not re.fullmatch(r"candidate-[0-9]+", candidate) or candidate not in parent["builds"]:
        raise ValueError("Choose an existing non-original candidate from the parent pilot")
    current_runtime = runtime_identity()
    parent_runtime = parent["provenance"]["runtime"]
    platform_changed = current_runtime != parent_runtime
    if platform_changed and (not allow_platform_change or
            {k: v for k, v in current_runtime.items() if k != "platform"} !=
            {k: v for k, v in parent_runtime.items() if k != "platform"}):
        raise IntegrityError("Runner software/environment changed since parent pilot; only a platform-only change can be explicitly acknowledged")
    source_dir = Path(parent["provenance"]["source_run_dir"]).resolve(strict=True)
    if output_dir.is_relative_to(source_dir):
        raise ValueError("Keep follow-up output outside the frozen source run")
    source, _, old_sql = load_run(source_dir, verify_runtime=False)
    if database_identity(source["database"]["path"]) != source["database"]:
        raise IntegrityError("Parent source database changed")
    if digest(source) != parent["provenance"]["source_manifest_sha256"]:
        raise IntegrityError("Parent source manifest differs")
    builds = {name: parent["builds"][name] for name in ("original", candidate)}
    for build in builds.values():
        if database_identity(build["database"]["path"]) != build["database"]:
            raise IntegrityError("Measurement database changed since parent pilot")
    policy = parent["policy"]
    settings = {**parent["provenance"]["settings"], "warmups": 1, "trials": trials}
    if mode == "regression":
        if not query_ids or len(set(query_ids)) != len(query_ids) or not set(query_ids) <= set(old_sql):
            raise ValueError("Select unique frozen query-part IDs for regression diagnostics")
        workload = [{"id": query, "sql": old_sql[query]} for query in query_ids]
        workload_source = {"kind": "parent_frozen_subset", "parent_manifest_sha256": digest(source)}
    else:
        from run_benchmark import generate_queries

        original_source = source["workload_source"]
        if original_source["kind"] != "benchbox_tpcds" or original_source["seed"] == workload_seed:
            raise ValueError("Holdout requires a BenchBox source and a different parameter seed")
        generated = {query["id"]: query["sql"] for query in generate_queries("all", workload_seed, original_source["requested_scale"])}
        workload = [{"id": query["id"], "sql": generated[query["id"]]} for query in source["queries"]]
        if not any(query["sql"] != old_sql[query["id"]] for query in workload):
            raise IntegrityError("Holdout generation did not change any SQL")
        workload_source = {"kind": "benchbox_tpcds_holdout", "seed": workload_seed,
                           "requested_scale": original_source["requested_scale"], "parent_manifest_sha256": digest(source)}
    weights = {query["id"]: parent["provenance"]["query_weights"][query["id"]] for query in workload}
    orders = round_orders(list(builds), rounds, order_seed)
    code = sorted(Path(__file__).parent.glob("*.py")) + [Path(__file__).parent.parent / "layout_advisor.py"]
    plan = {"phase": "layout_followup", "mode": mode, "status": "RUNNING", "created_at": utc_now(),
            "parent_pilot": str(pilot_dir), "parent_comparison_sha256": file_hash(parent_path),
            "candidate_fixed_before_validation": candidate, "builds": builds, "policy_unchanged": policy,
            "settings": settings, "rounds": rounds, "round_orders": orders, "order_seed": order_seed,
            "workload_source": workload_source, "query_weights": weights,
            "changed_sql_parts": sum(query["sql"] != old_sql[query["id"]] for query in workload),
            "runtime": runtime_identity(), "code_sha256": digest({path.name: file_hash(path) for path in code}),
            "parent_runtime": parent_runtime, "platform_change_acknowledged": platform_changed and allow_platform_change,
            "cache_policy": "Fresh reader per layout/block, one selected-workload warmup; no OS cache flush",
            "limitations": ["Targeted warmup context differs from full-workload context" if mode == "regression" else "Single held-out parameter seed; no new scale or layout search",
                            "No independent answer oracle; result row counts checked, exact input data previously validated",
                            "Repeatability labels and existing thresholds are descriptive, not significance tests"]}
    output_dir.mkdir(parents=True)
    atomic_json(output_dir / "plan.json", plan)
    samples = []
    try:
        snapshot = output_dir / "code-snapshot"
        snapshot.mkdir()
        for path in code:
            shutil.copyfile(path, snapshot / path.name)
        if digest({path.name: file_hash(snapshot / path.name) for path in code}) != plan["code_sha256"]:
            raise IntegrityError("Code changed while freezing follow-up provenance")
        frozen = prepare(output_dir / "source-run", builds["original"]["database"]["path"], workload, settings, workload_source)
        if frozen["database"] != builds["original"]["database"]:
            raise IntegrityError("Original database changed before workload freeze")
        plan["frozen_manifest_sha256"] = digest(frozen)
        atomic_json(output_dir / "plan.json", plan)
        for block, order in enumerate(orders, 1):
            for name in order:
                run_dir = output_dir / "runs" / f"round-{block:02d}" / name
                print(f"{mode} block {block}/{rounds}: {name}", flush=True)
                prepared = prepare(run_dir, builds[name]["database"]["path"], workload, settings, workload_source)
                if prepared["database"] != builds[name]["database"]:
                    raise IntegrityError("Measurement database changed since parent pilot")
                execute(run_dir, "run")
                current, journal, _ = load_run(run_dir)
                report = write_reports(None, current, journal)
                samples.append({"candidate": name, "round": block, "run_dir": str(run_dir),
                                "eligible": report["eligible_for_uninterrupted_performance_comparison"],
                                "journal_sha256": file_hash(run_dir / "attempts.jsonl"),
                                "measurements": [row for row in attempts(journal) if row["phase"] == "measurement"]})
                atomic_json(output_dir / "samples.json", samples)
                if report["last_invocation_status"] == "INTERRUPTED":
                    raise KeyboardInterrupt
        if mode == "regression":
            result = regression_summary(samples, candidate, list(weights), rounds, trials, policy)
        else:
            result = summarize(samples, builds, weights, rounds, policy["expected_workload_runs"],
                               policy["minimum_runtime_gain"], policy["max_query_regression_ratio"],
                               policy["query_regression_absolute_floor_ms"])
            result["recommendation_scope"] = "Held-out seed validation of one fixed candidate versus original; parent pilot is unchanged"
        plan["status"] = "COMPLETED" if result["comparison_complete"] else "INCOMPLETE"
        result["provenance"] = dict(plan)
        atomic_json(output_dir / "followup.json", result)
        stream = io.StringIO()
        fields = ["query_id", "original_median_ms", "candidate_median_ms", "change_percent", "regression"]
        if mode == "regression":
            fields += ["regressed_blocks", "paired_blocks", "repeatability"]
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(row for row in result["query_comparisons"] if mode == "regression" or row["candidate"] == candidate)
        atomic_bytes(output_dir / "query_comparison.csv", stream.getvalue().encode())
        atomic_json(output_dir / "plan.json", plan)
        return result
    except BaseException:
        plan["status"] = "INTERRUPTED_OR_ERROR"
        atomic_json(output_dir / "plan.json", plan)
        raise
