"""Create a clean source/report/evidence ZIP and a checksum manifest."""

import argparse
import json
import subprocess
import zipfile
from pathlib import Path

from recoverable.storage import file_hash, atomic_json

ROOT = Path(__file__).resolve().parents[1]


def package(output, experiment_dir):
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    git_commit = None
    git_worktree_dirty = None
    try:
        top = subprocess.check_output(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()
        if Path(top).resolve() != ROOT:
            raise ValueError("Source is an extracted directory, not this Git worktree")
        listed = subprocess.check_output(["git", "ls-files", "-c", "-o", "--exclude-standard", "-z"], cwd=ROOT).decode().split("\0")
        sources = sorted({ROOT / item for item in listed if item and (ROOT / item).is_file()})
        git_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        git_worktree_dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip())
    except (subprocess.CalledProcessError, ValueError):
        sources = []
        for name in ("baseline", "docs", "scripts", "tests", "experiments", "report", "results/summaries"):
            sources.extend(path for path in (ROOT / name).rglob("*") if path.is_file())
        sources.extend(path for path in ROOT.iterdir() if path.is_file() and (path.suffix in {".md", ".txt"} or path.name == ".gitignore"))
        sources.extend(path for path in (ROOT / "data/README.md", ROOT / "results/raw/README.md") if path.exists())
    members = {}
    for path in sources:
        relative = path.relative_to(ROOT)
        if any(part in {".git", ".venv", "__pycache__", "deliverables", "build", "upstream"} for part in relative.parts):
            continue
        if relative.name.startswith('.env') and relative.name != '.env.example':
            continue
        if relative.parts[0] == 'data' and relative != Path('data/README.md'):
            continue
        if relative.is_relative_to('results/raw') and relative != Path('results/raw/README.md'):
            continue
        if relative.suffix in {".duckdb", ".zst", ".dat", ".wal"}:
            raise ValueError(f"Unexpected generated warehouse file in source listing: {relative}")
        members["tpcds-benchmark/" + str(relative)] = path
    if "tpcds-benchmark/report/tpcds-report.pdf" not in members:
        raise ValueError("Build the final PDF before packaging")
    evidence = {}
    for path in experiment_dir.rglob("*"):
        if not path.is_file() or path.suffix not in {".json", ".jsonl", ".csv", ".sql", ".log", ".py"}:
            continue
        relative = path.relative_to(experiment_dir)
        if any(part in {"values", "spill", "generation"} or part.startswith('comparison-interrupted-') for part in relative.parts):
            continue
        if path.stat().st_size > 5 * 1024**2:
            continue
        name = "tpcds-benchmark/evidence/four-scales/" + str(relative)
        members[name] = path
        evidence[name] = file_hash(path)
    manifest = {"git_commit": git_commit, "git_worktree_dirty": git_worktree_dirty,
                "scope": "Source, report and compact final-run evidence; warehouse data/databases/environments excluded",
                "files": {name: {"sha256": file_hash(path), "bytes": path.stat().st_size} for name, path in members.items()}}
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, path in members.items():
            archive.write(path, name)
        archive.writestr("tpcds-benchmark/SUBMISSION-MANIFEST.json", json.dumps(manifest, indent=2) + "\n")
        if archive.testzip() is not None:
            raise ValueError("ZIP CRC verification failed")
    atomic_json(output.with_suffix(".manifest.json"), {"zip": output.name, "sha256": file_hash(output),
                "bytes": output.stat().st_size, "members": len(members) + 1, "git_commit": manifest["git_commit"]})
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("deliverables/tpcds-submission.zip"))
    parser.add_argument("--experiment-dir", type=Path, required=True)
    args = parser.parse_args()
    print(package(args.output, args.experiment_dir))
