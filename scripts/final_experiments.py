"""Reproduce budgeted capacity probes and the four-scale fixed-layout experiment."""

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import duckdb
import zstandard

from recoverable.runner import database_identity, load_run
from recoverable.storage import atomic_json, digest, file_hash, utc_now

ROOT = Path(__file__).resolve().parents[1]
PYTHON = str(ROOT / ".venv/bin/python")
BENCHBOX = str(ROOT / ".venv/bin/benchbox")


def command(arguments, log, limit=3600, environment=None):
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    with log.open("w") as stream:
        result = subprocess.run(["timeout", "--signal=INT", "--kill-after=15s", f"{max(1, limit):g}s", *map(str, arguments)],
                                cwd=ROOT, env=environment, stdout=stream, stderr=subprocess.STDOUT)
    return {"command": list(map(str, arguments)), "exit_code": result.returncode,
            "wall_seconds": time.perf_counter() - started, "log": str(log)}


def generation(scale, directory, data_dir, budget=600):
    directory = directory.resolve()
    data_dir = data_dir.resolve()
    if directory.exists() or data_dir.exists():
        raise ValueError("Generation/data directory already exists; use fresh paths to avoid cached generation timings")
    directory.mkdir(parents=True)
    started = time.perf_counter()
    phases = []
    environment = dict(os.environ, BENCHBOX_OUTPUT_DIR=str(directory))
    for phase in ("generate", "load"):
        remaining = budget - (time.perf_counter() - started)
        if remaining <= 0:
            break
        print(f"SF{scale}: {phase}, remaining generation/load budget {remaining:.0f}s", flush=True)
        args = [BENCHBOX, "run", "--platform", "duckdb", "--benchmark", "tpcds", "--scale", str(scale),
                "--phases", phase, "--seed", "42", "--platform-option", "memory_limit=4GB",
                "--platform-option", "threads=4", "--output", str(data_dir), "--non-interactive"]
        item = command(args, directory / f"{phase}.log", remaining, environment)
        item["phase"] = phase
        phases.append(item)
        atomic_json(directory / "generation.json", {"scale": scale, "phases": phases})
        if item["exit_code"]:
            break
    database = directory / "databases" / f"tpcds_sf{scale}" / f"tpcds_sf{scale}_notuning_noconstraints.duckdb"
    success = len(phases) == 2 and all(phase["exit_code"] == 0 for phase in phases) and database.exists()
    result = {"scale": scale, "success": success, "budget_seconds": budget, "phases": phases,
              "wall_seconds": time.perf_counter() - started, "data_dir": str(data_dir / f"tpcds_sf{scale}")}
    if success:
        result["database"] = database_identity(database)
        with duckdb.connect(str(database), read_only=True) as connection:
            tables = connection.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='main' AND table_type='BASE TABLE' ORDER BY 1").fetchall()
            result["table_rows"] = {name: connection.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name, in tables}
        result["total_rows"] = sum(result["table_rows"].values())
        exports = sorted((directory / "results").glob("*.json"))
        matching = []
        for path in exports:
            native = json.loads(path.read_text())
            native_counts = {key: value["rows"] for key, value in native.get("tables", {}).items()}
            if native_counts == result["table_rows"]:
                matching.append({"path": str(path), "sha256": file_hash(path)})
        if not matching:
            raise ValueError("Native load export does not match independently read row counts")
        result["matching_native_exports"] = matching
    atomic_json(directory / "dataset.json", result)
    return result


def capacity(output_dir, budget=600, start=10, max_probes=4):
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    policy = {"generation_load_seconds": budget, "threads": 4, "memory_limit": "4GB", "query_timeout_seconds": 30,
              "database_byte_limit": 25 * 1024**3, "minimum_free_disk_bytes": 100 * 1024**3,
              "start_scale": start, "max_probes": max_probes, "probe_template_ids": "4,14,23,64,95",
              "selection": "Double SF until first failed generation/load, size, disk or representative-query probe; choose largest tested feasible"}
    report = {"created_at": utc_now(), "policy": policy, "probes": [], "reference_scale": None}
    atomic_json(output_dir / "capacity.json", report)
    for index in range(max_probes):
        scale = start * 2**index
        if shutil.disk_usage(ROOT).free < policy["minimum_free_disk_bytes"]:
            report["stop_reason"] = "Free disk reserve reached"
            break
        dataset = generation(scale, output_dir / f"sf{scale}", ROOT / "data" / f"{output_dir.name}-sf{scale}", budget)
        probe = {"scale": scale, "dataset": dataset, "feasible": False}
        if dataset["success"] and dataset["database"]["bytes"] <= policy["database_byte_limit"]:
            run = output_dir / f"sf{scale}" / "probe-run"
            prepared = command([PYTHON, "scripts/run_benchmark.py", "prepare", "--database", dataset["database"]["path"],
                                "--run-dir", run, "--scale", scale, "--queries", policy["probe_template_ids"],
                                "--warmups", "0", "--trials", "1", "--threads", "4", "--memory-limit", "4GB",
                                "--timeout-seconds", "30"], output_dir / f"sf{scale}" / "prepare-probe.log", 120)
            if not prepared["exit_code"]:
                execution = command([PYTHON, "scripts/run_benchmark.py", "run", "--run-dir", run],
                                    output_dir / f"sf{scale}" / "probe.log", 360)
                probe["execution"] = execution
                probe["feasible"] = execution["exit_code"] == 0
                if (run / "report.json").exists():
                    probe["report"] = json.loads((run / "report.json").read_text())
        report["probes"].append(probe)
        if probe["feasible"]:
            report["reference_scale"] = scale
        atomic_json(output_dir / "capacity.json", report)
        print(f"SF{scale}: feasible={probe['feasible']}", flush=True)
        if not probe["feasible"]:
            report["stop_reason"] = "First failed declared-budget probe"
            break
    report.setdefault("stop_reason", "Probe search ceiling reached; larger SF untested")
    if report["reference_scale"] is None:
        raise ValueError("No feasible reference found; inspect probe evidence")
    report["scope"] = "Largest tested feasible under explicit practical budgets, not an absolute hardware maximum"
    atomic_json(output_dir / "capacity.json", report)
    return report


def independent_fact_check(dataset, output):
    before = database_identity(dataset["database"]["path"])
    files = sorted(Path(dataset["data_dir"]).glob("store_sales*.dat.zst"))
    if not files:
        raise ValueError("Generated store_sales input files are unavailable")
    rows = quantity = paid_cents = 0
    sources = []
    started = time.perf_counter()
    for path in files:
        sources.append({"path": str(path), "sha256": file_hash(path)})
        with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as reader, io.TextIOWrapper(reader) as text:
            for line in text:
                fields = line.rstrip("\r\n").split("|")
                if len(fields) == 24 and fields[-1] == "":
                    fields.pop()
                if len(fields) != 23:
                    raise ValueError("Unexpected TPC-DS store_sales record width")
                rows += 1
                if fields[10]:
                    quantity += int(fields[10])
                if fields[20]:
                    whole, fraction = fields[20].split(".")
                    if len(fraction) != 2:
                        raise ValueError("Expected two decimal places in ss_net_paid")
                    paid_cents += int(whole + fraction)
    with duckdb.connect(before["path"], read_only=True) as connection:
        observed = connection.execute("SELECT count(*),sum(ss_quantity),sum(ss_net_paid) FROM store_sales").fetchone()
    actual = [observed[0], int(observed[1]), int(observed[2] * 100)]
    expected = [rows, quantity, paid_cents]
    if database_identity(before["path"]) != before:
        raise ValueError("Database changed during independent data check")
    result = {"method": "Independent Python decompression/parsing of all generated store_sales rows; exact integer quantity and money cents",
              "columns": ["count", "sum_quantity", "sum_net_paid_cents"], "python": expected, "duckdb": actual,
              "equal": expected == actual, "sources": sources, "wall_seconds": time.perf_counter() - started,
              "scope": "Independent load/aggregate sanity check, not complete official query qualification"}
    atomic_json(output, result)
    if not result["equal"]:
        raise ValueError("Independent raw-data aggregate check failed")
    return result


def four_scales(capacity_path, output_dir, rounds=4, resume=False):
    capacity_report = json.loads(capacity_path.read_text())
    reference = capacity_report["reference_scale"]
    scales = [reference // 10, reference // 5, reference // 2, reference]
    if reference % 10 or len(set(scales)) != 4:
        raise ValueError("Reference must permit four distinct integer scales at requested fractions")
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=resume)
    datasets = {probe["scale"]: probe["dataset"] for probe in capacity_report["probes"] if probe["feasible"]}
    state = {"status": "RUNNING", "reference_scale": reference, "scales": scales, "rounds": rounds,
             "fixed_candidate": ["ss_sold_date_sk", "ss_item_sk"], "seed": 42, "results": [],
             "capacity_path": str(capacity_path.resolve()), "capacity_sha256": file_hash(capacity_path)}
    if resume:
        previous = json.loads((output_dir / "experiment.json").read_text())
        if any(previous[key] != state[key] for key in ("reference_scale", "scales", "rounds", "fixed_candidate", "seed", "capacity_sha256")):
            raise ValueError("Resume protocol differs from saved experiment")
        state["results"] = previous["results"]
    atomic_json(output_dir / "experiment.json", state)
    for scale in scales:
        if any(row["scale"] == scale for row in state["results"]):
            print(f"SF{scale} completed previously; preserved", flush=True)
            continue
        print(f"Final experiment SF{scale}", flush=True)
        folder = output_dir / f"sf{scale}"
        folder.mkdir(exist_ok=resume)
        dataset = json.loads((folder / "dataset.json").read_text()) if (folder / "dataset.json").exists() else datasets.get(scale)
        if dataset is None:
            dataset = generation(scale, folder / "generation", ROOT / "data" / f"{output_dir.name}-sf{scale}",
                                 capacity_report["policy"]["generation_load_seconds"])
            if not dataset["success"]:
                raise ValueError(f"Required SF{scale} did not generate/load")
        atomic_json(folder / "dataset.json", dataset)
        if database_identity(dataset["database"]["path"]) != dataset["database"]:
            raise ValueError("Saved source database changed")
        source, votes, comparison = folder / "source", folder / "votes", folder / "comparison"
        steps = [
            ([PYTHON, "scripts/run_benchmark.py", "prepare", "--database", dataset["database"]["path"], "--run-dir", source,
              "--scale", scale, "--queries", "all", "--seed", "42"], "prepare", 180),
            ([PYTHON, "scripts/layout_advisor.py", "vote", "--run-dir", source, "--table", "store_sales", "--output-dir", votes], "vote", 180),
        ]
        for args, name, limit in steps:
            if name == "prepare" and source.exists():
                load_run(source)
                continue
            if name == "vote" and votes.exists():
                manifest, _, _ = load_run(source)
                saved = json.loads((votes / "candidate_votes.json").read_text())
                if saved["provenance"]["source_manifest_sha256"] != digest(manifest):
                    raise ValueError("Saved vote source changed")
                continue
            outcome = command(args, folder / f"{name}.log", limit)
            if outcome["exit_code"]:
                raise ValueError(f"SF{scale} {name} failed")
        shortlist = json.loads((votes / "layout_candidates.json").read_text())["candidates"]
        chosen = next(item for item in shortlist if item["order_by"] == state["fixed_candidate"])
        if not (comparison / "comparison.json").exists():
            compare = command([PYTHON, "scripts/layout_advisor.py", "compare", "--votes-dir", votes, "--output-dir", comparison,
                               "--rounds", rounds, "--threads", "4", "--memory-limit", "4GB", "--timeout-seconds", "30",
                               "--candidates", f"original,{chosen['id']}"], folder / "comparison.log", 3600)
            if compare["exit_code"]:
                raise ValueError(f"SF{scale} comparison failed or incomplete; inspect journals")
        result = json.loads((comparison / "comparison.json").read_text())
        if not result["comparison_complete"]:
            raise ValueError("Saved comparison is incomplete; do not resume performance trials")
        for build in result["builds"].values():
            if database_identity(build["database"]["path"]) != build["database"]:
                raise ValueError("Saved measurement database changed")
        original = result["builds"]["original"]["database"]["path"]
        candidate = result["builds"][chosen["id"]]["database"]["path"]
        if (folder / "value-validation" / "validation.json").exists():
            validated = json.loads((folder / "value-validation" / "validation.json").read_text())
            validation = {"exit_code": 0 if validated["all_passed"] else 1}
        else:
            validation = command([PYTHON, "scripts/validate_results.py", "--run-dir", source, "--original", original,
                                  "--candidate", candidate, "--output-dir", folder / "value-validation"], folder / "value-validation.log", 1800)
        if validation["exit_code"]:
            raise ValueError("Query values have unresolved differences; inspect validation artifacts")
        check = independent_fact_check(dataset, folder / "independent-check.json")
        state["results"].append({"scale": scale, "folder": str(folder), "candidate": chosen["id"],
                                  "comparison_sha256": file_hash(comparison / "comparison.json"),
                                  "values_exit_code": validation["exit_code"], "independent_check": check["equal"]})
        atomic_json(output_dir / "experiment.json", state)
    state["status"] = "COMPLETED"
    atomic_json(output_dir / "experiment.json", state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capacity")
    cap.add_argument("--output-dir", type=Path, required=True)
    cap.add_argument("--budget", type=int, default=600)
    cap.add_argument("--start", type=int, default=10)
    cap.add_argument("--max-probes", type=int, default=4)
    final = sub.add_parser("run")
    final.add_argument("--capacity", type=Path, required=True)
    final.add_argument("--output-dir", type=Path, required=True)
    final.add_argument("--rounds", type=int, default=4)
    final.add_argument("--resume", action="store_true", help="Reuse completed immutable scale/comparison artifacts; never resume interrupted performance trials")
    args = parser.parse_args()
    if args.command == "capacity":
        capacity(args.output_dir, args.budget, args.start, args.max_probes)
    else:
        four_scales(args.capacity, args.output_dir, args.rounds, args.resume)


if __name__ == "__main__":
    main()
