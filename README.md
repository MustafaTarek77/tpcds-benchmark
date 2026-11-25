# TPC-DS benchmark reproduction

Personal master's project for INFO-H419 Data Warehouses, Part I: reproduce a
local TPC-DS workload with DuckDB, measure performance at four dataset scales,
and document a verifiable contribution over a pinned public implementation.

## Current status

The selected upstream baseline is BenchBox v0.5.1,
pinned to commit `91d357a1a2e4a6f327e7f14717c98470e3aa2f79`; see
[the candidate assessment](docs/baseline-assessment.md).
An SF1 dataset has been generated and loaded with the baseline's bundled TPC-DS
4.0.0 tools. Using DuckDB 2.0.0, all 99 query IDs passed one warmup and one measured
pass. Four multipart IDs expand this to 103 parts per pass, or 206 executions total.
All 25 database table counts match the saved upstream export: 19,557,376 rows and
a 292.51 MiB database. Reference-answer checks were skipped for the stream-seeded
parameters; independent correctness validation and the four-scale experiment remain
outstanding. See [the 99-ID coverage table](results/summaries/coverage-sf1-20261124-templates.csv),
[detailed coverage summary](results/summaries/coverage-sf1-20261124.json), and
[baseline commands](baseline/README.md).

This is an educational reproduction. It does not claim official TPC-DS compliance.

## Recovery extension under review

The local execution layer in [`scripts/run_benchmark.py`](scripts/run_benchmark.py)
freezes BenchBox-generated SQL, enforces per-query deadlines, saves each attempt,
and supports explicit resume/retry without erasing failures. Implementation is in
[`scripts/recoverable/`](scripts/recoverable/); commands, file formats, timing
semantics and limitations are in [the runner guide](scripts/README.md#recoverable-execution-layer).

The first implementation targets Linux. Integration covered all 103 SF1 parts in
warmup and measurement, plus a separate timeout/retry fixture. Recovery tests use
real processes and deliberate interruptions. The original BenchBox coverage results
above remain separate from these new-runner integration checks.

## Setup

Prerequisites: Python 3.12 for the initial environment, its virtual environment
support, Git, and internet access for package and extension installation.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-lock.txt
```

`requirements-lock.txt` captures the tested Python 3.12 / Ubuntu environment;
`requirements.txt` lists direct dependencies. The snapshot does not include artifact
hashes or guarantee compatibility on other platforms.

Verify the engine and download/load the official extension without generating data:

```bash
python - <<'PY'
import duckdb

with duckdb.connect() as con:
    con.execute("INSTALL tpcds")
    con.execute("LOAD tpcds")
    print("DuckDB:", duckdb.__version__)
    print("Available templates:", con.execute("SELECT count(*) FROM tpcds_queries()").fetchone()[0])
PY
```

DuckDB's extension supplies engine functionality; it does not replace the
assignment's requirement to start from a selected GitHub implementation.

## Repository layout

```text
.
├── PLAN.md                     # Scope, phases, and success criteria
├── README.md                   # Entry point and setup
├── requirements.txt            # Pinned Python dependencies
├── requirements-lock.txt       # Tested environment snapshot
├── docs/                       # Architecture, decisions, research, methodology
├── baseline/                   # Upstream provenance and checkout guidance
├── scripts/                    # Future local orchestration and analysis
├── experiments/                # Versioned experiment configurations
├── data/                       # Local generated databases and scratch data
├── results/
│   ├── raw/                    # Local detailed run records
│   └── summaries/              # Small versioned analysis outputs
└── report/                     # Report sources and selected figures
```

Start with [the architecture and flow](docs/architecture.md), then consult
[the implementation plan](PLAN.md) and [the decision log](docs/decisions.md).
Directory README files define what belongs in each location. The structure
will adapt to the selected upstream rather than duplicate its implementation.

## Next milestone

Review the recovery extension, validate selected answers independently, and finalize
the measurement protocol before choosing the four experiment scales. See
[baseline setup](baseline/README.md) and [runner commands](scripts/README.md).
