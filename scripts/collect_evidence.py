"""Audit durable experiments and export compact report inputs."""

import argparse
import collections
import json
import os
import platform
import shutil
from pathlib import Path

from recoverable.runner import attempts, database_identity, load_run, write_reports
from recoverable.storage import atomic_json, digest, file_hash
from advisor.evaluation import summarize
from advisor.followup import regression_summary
from validate_results import compare_values

ROOT = Path(__file__).resolve().parents[1]
CHECKED = {}


def check_database(identity):
    key = identity["path"]
    if key not in CHECKED:
        CHECKED[key] = database_identity(key)
    if CHECKED[key] != identity:
        raise ValueError(f"Database fingerprint changed: {key}")


def audit(directory, report_name="comparison.json"):
    directory = Path(directory)
    report = json.loads((directory / report_name).read_text())
    plan = report["provenance"]
    if not report["comparison_complete"] or plan["status"] != "COMPLETED":
        raise ValueError("Incomplete experiment cannot be exported as final evidence")
    code = list((directory / "code-snapshot").glob("*.py"))
    expected_code = plan.get("comparison_code_sha256", plan.get("code_sha256"))
    if digest({path.name: file_hash(path) for path in code}) != expected_code:
        raise ValueError("Archived source fingerprint differs")
    source_dir = directory / "source-run" if report_name == "followup.json" else Path(plan["source_run_dir"])
    source, _, _ = load_run(source_dir, verify_runtime=False)
    builds = report.get("builds", plan.get("builds"))
    for build in builds.values():
        check_database(build["database"])
    samples = json.loads((directory / "samples.json").read_text())
    count = 0
    for sample in samples:
        run = Path(sample["run_dir"])
        manifest, journal, _ = load_run(run, verify_runtime=False)
        assert manifest["queries"] == source["queries"]
        assert manifest["database"] == builds[sample["candidate"]]["database"]
        assert manifest["runtime"] == plan["runtime"] and manifest["settings"] == plan["settings"]
        assert file_hash(run / "attempts.jsonl") == sample["journal_sha256"]
        assert write_reports(None, manifest, journal)["eligible_for_uninterrupted_performance_comparison"]
        history = attempts(journal)
        assert all(row["status"] == "SUCCESS" for row in history)
        assert sample["measurements"] == [row for row in history if row["phase"] == "measurement"]
        assert len(history) == len(source["queries"]) * (plan["settings"]["warmups"] + plan["settings"]["trials"])
        count += len(history)
    rounds = len(plan["round_orders"])
    if plan.get("mode") == "regression":
        computed = regression_summary(samples, plan["candidate_fixed_before_validation"], list(plan["query_weights"]),
                                      rounds, plan["settings"]["trials"], plan["policy_unchanged"])
        assert computed["query_comparisons"] == report["query_comparisons"]
    else:
        policy = report["policy"]
        computed = summarize(samples, builds, plan["query_weights"], rounds, policy["expected_workload_runs"],
                             policy["minimum_runtime_gain"], policy["max_query_regression_ratio"], policy["query_regression_absolute_floor_ms"])
        assert computed["layouts"] == report["layouts"]
        assert computed["recommended_layout"] == report["recommended_layout"]
    return {"raw_directory": str(directory), "report_sha256": file_hash(directory / report_name),
            "source_manifest_sha256": digest(source), "code_sha256": expected_code,
            "successful_executions": count, "rounds": rounds, "runtime": plan["runtime"],
            "recommended_layout": report["recommended_layout"], "policy": report.get("policy", plan.get("policy_unchanged")),
            "layouts": report.get("layouts"),
            "query_comparisons": [{k: v for k, v in row.items() if not k.endswith("block_medians_ms")} for row in report["query_comparisons"]],
            "audit": "Journal chains, frozen SQL, database bytes, settings, code snapshots and recomputed decisions verified"}


def check_values(directory):
    directory = Path(directory)
    report = json.loads((directory / "validation.json").read_text())
    if not report["all_checked"] or not report["all_passed"]:
        raise ValueError("Query values have unresolved differences")
    for identity in report["databases"].values():
        check_database(identity)
    fingerprints = {}
    for row in report["queries"]:
        suffix = "-canonical" if row["status"] == "PASS_DETERMINISTIC_VARIANT" else ""
        files = [directory / "values" / f"{row['query_id']}-{name}{suffix}.json" for name in ("original", "candidate")]
        assert compare_values(*[json.loads(path.read_text()) for path in files])["equal"]
        for path in files:
            fingerprints[str(path.relative_to(directory))] = file_hash(path)
    atomic_json(directory / "value-fingerprints.json", fingerprints)
    return {"raw_directory": str(directory), "summary_sha256": file_hash(directory / "validation.json"),
            "value_fingerprints_sha256": file_hash(directory / "value-fingerprints.json"),
            "status_counts": dict(collections.Counter(row["status"] for row in report["queries"])),
            "relative_float_tolerance": report["relative_float_tolerance"], "absolute_float_tolerance": report["absolute_float_tolerance"],
            "scope": report["scope"]}


def collect(experiment_dir, capacity_path, output, include_history=False):
    experiment_dir = Path(experiment_dir)
    experiment = json.loads((experiment_dir / "experiment.json").read_text())
    if experiment["status"] != "COMPLETED":
        raise ValueError("Four-scale experiment has not completed")
    capacity = json.loads(Path(capacity_path).read_text())
    scales = []
    for entry in experiment["results"]:
        folder = Path(entry["folder"])
        print(f"Auditing SF{entry['scale']}", flush=True)
        result = audit(folder / "comparison")
        values = check_values(folder / "value-validation")
        independent = json.loads((folder / "independent-check.json").read_text())
        assert independent["equal"] and independent["python"] == independent["duckdb"]
        for item in independent["sources"]:
            assert file_hash(item["path"]) == item["sha256"]
        dataset = json.loads((folder / "dataset.json").read_text())
        check_database(dataset["database"])
        scales.append({"scale": entry["scale"], "dataset": dataset, "comparison": result, "values": values,
                       "independent_check": {key: value for key, value in independent.items() if key != "sources"},
                       "independent_check_sha256": file_hash(folder / "independent-check.json")})
    history_path = ROOT / "results/summaries/followup-evaluation-20261126.json"
    followups, pilot_values = [], []
    if include_history:
        for scale in (1, 2):
            followups.append({"scale": scale, "mode": "regression", **audit(ROOT / f"results/raw/advisor-regression-sf{scale}-20261125", "followup.json")})
            heldout = ROOT / (f"results/raw/advisor-holdout-sf1-seed123-20261125" if scale == 1 else "results/raw/advisor-holdout-sf2-seed123-20261126-current-kernel")
            followups.append({"scale": scale, "mode": "holdout", "parameter_seed": 123, **audit(heldout, "followup.json")})
        pilot_values = [check_values(path) for path in sorted((ROOT / "results/raw/final-value-checks-20261126").glob("sf*-seed*")) if path.is_dir()]
        atomic_json(history_path, {"followups": followups, "pilot_values": pilot_values,
                                  "scope": "Historical diagnostic/held-out experiments audited locally, including their distinct kernel versions"})
    elif history_path.exists():
        historical = json.loads(history_path.read_text())
        followups, pilot_values = historical["followups"], historical["pilot_values"]
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name"))
    memory = next(line.split(":", 1)[1].strip() for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemTotal:"))
    summary = {"status": "COMPLETE", "experiment_directory": str(experiment_dir), "reference_scale": experiment["reference_scale"],
               "scales": scales, "capacity": capacity, "capacity_sha256": file_hash(capacity_path),
               "followups": followups, "pilot_value_checks": pilot_values, "history_reaudited": include_history,
               "machine": {"cpu": cpu, "logical_cores": os.cpu_count(), "memory": memory, "platform": platform.platform()},
               "successful_final_executions": sum(row["comparison"]["successful_executions"] for row in scales),
               "successful_followup_executions": sum(row["successful_executions"] for row in followups),
               "notes": ["Final comparisons share the current kernel; historical follow-ups record their original kernels and are not pooled",
                         "Largest tested feasible reference is budget-specific, not the machine's absolute maximum",
                         "Result-value equality is relative to the original layout on the same engine; no official qualification claim",
                         "Independent generated-file aggregates provide a separate load/data sanity check",
                         "Recommendations may retain the original layout and do not imply globally optimal physical design"]}
    atomic_json(output, summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment-dir", type=Path, required=True)
    parser.add_argument("--capacity", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("results/summaries/final-evaluation-20261126.json"))
    parser.add_argument("--include-history", action="store_true", help="Reaudit locally available historical pilot databases; omitted on fresh reproductions")
    args = parser.parse_args()
    collect(args.experiment_dir, args.capacity, args.output, args.include_history)
