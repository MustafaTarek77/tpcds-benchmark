"""Preview or remove obsolete pilot data after preserving its audited evidence."""

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from collect_evidence import audit, check_values
from recoverable.storage import atomic_json

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "results/raw"
FINAL = RAW / "four-scales-20261126"
HISTORY = ROOT / "results/summaries/followup-evaluation-20261126.json"


def assert_idle():
    names = {"layout_advisor.py", "final_experiments.py", "validate_results.py", "run_benchmark.py"}
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            arguments = (process / "cmdline").read_bytes().decode(errors="replace").split("\0")
            if any(Path(argument).name in names for argument in arguments if argument):
                raise RuntimeError(f"Benchmark process {process.name} is still running; stop it before cleanup/preparation")
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue


def preserve_history():
    if HISTORY.exists():
        return
    followups = []
    for scale in (1, 2):
        followups.append({"scale": scale, "mode": "regression", **audit(RAW / f"advisor-regression-sf{scale}-20261125", "followup.json")})
        directory = RAW / ("advisor-holdout-sf1-seed123-20261125" if scale == 1 else "advisor-holdout-sf2-seed123-20261126-current-kernel")
        followups.append({"scale": scale, "mode": "holdout", "parameter_seed": 123, **audit(directory, "followup.json")})
    values = [check_values(path) for path in sorted((RAW / "final-value-checks-20261126").glob("sf*-seed*")) if path.is_dir()]
    atomic_json(HISTORY, {"followups": followups, "pilot_values": values,
                         "scope": "Historical experiments audited before obsolete database copies were removed; metadata, SQL, journals and value files retained"})


def archive_incomplete():
    if not FINAL.exists():
        return []
    archived = []
    for directory in FINAL.glob("sf*/comparison"):
        result = directory / "comparison.json"
        if result.exists() and json.loads(result.read_text())["comparison_complete"]:
            continue
        target = directory.with_name("comparison-interrupted-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        directory.rename(target)
        atomic_json(target / "ARCHIVED.json", {"reason": "Interrupted comparison; excluded from final performance results", "original_path": str(directory)})
        archived.append(str(target))
    return archived


def removable():
    directories = [ROOT / "data/smoke-sf1", ROOT / "data/layout-pilot-sf2"]
    capacity = RAW / "capacity-20261126/capacity.json"
    if capacity.exists():
        record = json.loads(capacity.read_text())
        if any(probe["scale"] == 40 and probe["feasible"] is None for probe in record["probes"]):
            directories.append(ROOT / "data/capacity-20261126-sf40")
    prefixes = ("smoke-sf1-", "coverage-sf1-", "layout-pilot-sf2-", "runner-review-",
                "advisor-build-", "advisor-compare-sf1-20261125", "advisor-compare-sf2-20261125",
                "advisor-holdout-", "advisor-regression-")
    files = []
    for folder in RAW.iterdir():
        if folder.is_dir() and folder.name.startswith(prefixes):
            files.extend(folder.rglob("*.duckdb"))
            files.extend(folder.rglob("*.wal"))
            directories.extend(path for path in folder.rglob("*") if path.is_dir() and (path.name.endswith(".duckdb.tmp") or path.name == "spill"))
    for folder in FINAL.glob("sf*/comparison-interrupted-*"):
        files.extend(folder.rglob("*.duckdb"))
        files.extend(folder.rglob("*.wal"))
        directories.extend(path for path in folder.rglob("*") if path.is_dir() and (path.name.endswith(".duckdb.tmp") or path.name == "spill"))
    directories = sorted(set(path for path in directories if path.exists()))
    directories = [path for path in directories if not any(path != other and path.is_relative_to(other) for other in directories)]
    files = sorted(set(path for path in files if path.exists() and not any(path.is_relative_to(directory) for directory in directories)))
    return directories, files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clean", action="store_true", help="Audit old evidence, archive incomplete comparisons and delete only obsolete data/copies")
    parser.add_argument("--prepare", action="store_true", help="Archive incomplete comparisons for fresh performance runs; no data deletion")
    args = parser.parse_args()
    if args.clean or args.prepare:
        assert_idle()
    if args.clean or args.prepare:
        print("Preserving audited historical evidence before preparation/cleanup...", flush=True)
        preserve_history()
    archived = archive_incomplete() if args.clean or args.prepare else []
    directories, files = removable()
    total = sum(path.stat().st_size for path in files)
    total += sum(item.stat().st_size for directory in directories for item in directory.rglob("*") if item.is_file())
    plan = {"mode": "DELETE" if args.clean else "PREVIEW", "approximate_gib": total / 1024**3,
            "directories": list(map(str, directories)), "database_files": list(map(str, files)), "archived_incomplete": archived,
            "protected": ["All completed final SF2/SF4 comparisons and evidence", "SF10/SF20 capacity source databases and generated data", "Final SF10/SF20 experiment inputs and completed runs"]}
    if args.prepare and not args.clean:
        print("Prepared fresh comparison paths; no warehouse data deleted.")
        return
    print(json.dumps(plan, indent=2))
    if args.clean:
        for path in files:
            path.unlink()
        for directory in directories:
            shutil.rmtree(directory)
        atomic_json(ROOT / "experiments/storage-cleanup-20261126.json", plan)
        print(f"Removed about {total / 1024**3:.2f} GiB; retained final-scale data and compact historical evidence.")
    else:
        print("Preview only. Add --clean to apply this audited cleanup.")


if __name__ == "__main__":
    main()
