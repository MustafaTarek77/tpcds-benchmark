# TPC-DS benchmark reproduction

Personal master's project for INFO-H419 Data Warehouses, Part I: reproduce a
local TPC-DS workload with DuckDB, measure performance at four dataset scales,
and document a verifiable contribution over a pinned public implementation.

## Current status

The selected upstream baseline is BenchBox v0.5.1,
pinned to commit `91d357a1a2e4a6f327e7f14717c98470e3aa2f79`; see
[the candidate assessment](docs/baseline-assessment.md).
The recoverable runner and workload-driven layout advisor are implemented. The
final experiment at **SF2, SF4, SF10 and SF20** completed **6,592 successful query
executions**, followed by evidence audits and **62 passing tests**.

Date/item ordering of `store_sales` reduced median workload runtime by 11.0%, 16.1%,
17.6% and 26.2%, respectively. The unchanged regression/cost rules recommend the
sorted layout only at SF20; the original remains recommended at smaller factors.
Query values passed directly for 411 of 412 scale/query-part comparisons; SF10 Q65 passed a distinct
deterministic validation variant. Independent generated-data aggregates also match.

Read the **[complete report-content draft](report/report-content.md)** and
[audited final results](results/summaries/final-evaluation-20261126.json).
The **[final PDF](report/tpcds-report.pdf)** follows the supplied technical-report
style, with two technical pages and one evidence appendix, authored by Mustafa Tarek.
It uses Liberation Serif as the recorded fallback for unavailable Times New Roman.
The clean submission ZIP is built under `deliverables/`; see
[the delivery/reproduction guide](docs/reproduction.md).

SF20 is the largest completed tested reference; SF40 was cancelled to bound time,
so no absolute hardware maximum is claimed. Some SF20 dimension/inventory counts
are smaller than SF10: cross-scale interpretation must account for this observed
nonstandard-scale behavior, detailed in the report. Same-engine value equivalence
and independent input checks do not constitute official answer qualification.

The earlier SF1 baseline covered all 99 template IDs (103 SQL parts) in warmup and
measurement. Its [coverage table](results/summaries/coverage-sf1-20261124-templates.csv),
[summary](results/summaries/coverage-sf1-20261124.json) and
[baseline commands](baseline/README.md) remain historical evidence.

This is an educational reproduction. It does not claim official TPC-DS compliance.

## Recoverable execution extension

The local execution layer in [`scripts/run_benchmark.py`](scripts/run_benchmark.py)
freezes BenchBox-generated SQL, enforces per-query deadlines, saves each attempt,
and supports explicit resume/retry without erasing failures. Implementation is in
[`scripts/recoverable/`](scripts/recoverable/); commands, file formats, timing
semantics and limitations are in [the runner guide](scripts/README.md#recoverable-execution-layer).

The first implementation targets Linux. Integration covered all 103 SF1 parts in
warmup and measurement, plus a separate timeout/retry fixture. Recovery tests use
real processes and deliberate interruptions. The original BenchBox coverage results
above remain separate from these new-runner integration checks.

## Layout advisor candidate voting

[`scripts/layout_advisor.py`](scripts/layout_advisor.py) parses the selected frozen
workload, ranks sort keys for one table, and proposes a bounded set of layouts.
Each vote retains query-level evidence and diagnostics. The original layout always
remains a candidate. The `build` command creates one isolated candidate and validates
exact table equality and preserved schema. The `compare` command runs repeated,
controlled workload comparisons and applies regression/build-cost guardrails before
making a pilot recommendation for that scale.
See [commands and scoring rules](scripts/README.md#layout-advisor-candidate-voting).

The SF1/SF2 pilots compared six layouts over six rounds per scale, with all 14,832
query executions successful. Date-plus-item sorting had the lowest median workload
time (about 20%/14% faster respectively), but exceeded the per-query regression gate
at both scales, so the conservative recommendation remains the original layout.
Timing ranges show variability; these pilots do not establish statistical significance.
See the [combined pilot summary](results/summaries/advisor-comparison-pilots-20261125.json).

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
├── scripts/                    # Runner, advisor, validation and orchestration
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

Part I implementation, experiments and report are complete. The
[Markdown content](report/report-content.md), [final PDF](report/tpcds-report.pdf)
and [reproduction guide](docs/reproduction.md) are the submission entry points.
The work is a solo submission; the report author is Mustafa Tarek.
