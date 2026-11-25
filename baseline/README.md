# Upstream baseline

Selected: **BenchBox v0.5.1**, commit
`91d357a1a2e4a6f327e7f14717c98470e3aa2f79`.
Repository: https://github.com/BenchBox-dev/benchbox.
The pin is in [`upstream.json`](upstream.json); evidence and tradeoffs are in
[`docs/baseline-assessment.md`](../docs/baseline-assessment.md).

Install the pinned baseline and engine from the project root:

```bash
source .venv/bin/activate
python -m pip install -r requirements-lock.txt
benchbox --version
```

For optional local source inspection:

```bash
git clone --depth 1 --branch v0.5.1 https://github.com/BenchBox-dev/benchbox.git baseline/upstream
git -C baseline/upstream checkout --detach 91d357a1a2e4a6f327e7f14717c98470e3aa2f79
git -C baseline/upstream rev-parse HEAD
```

Verify the SHA against `upstream.json`. Installation independently uses the full
commit in `requirements.txt` and `requirements-lock.txt`. The latter captures the
tested Python 3.12 / Ubuntu dependency versions, without artifact hashes.

The Python project is MIT, copyright Joe Harris / BenchBox Project. Bundled TPC
tools retain their TPC EULA and notices; preserve these if redistributing applicable
upstream code/tools. No upstream source has been copied into tracked project files.

Use the baseline's bundled generator for reproduction. Keep DuckDB extension
experiments separate. The three-query SF1 reproduction below has completed;
all 99 query IDs have subsequently been executed as described below. Independent
answer validation remains pending.

## Verified setup and preview

On 2026-11-24 the pinned source installed into Python 3.12.3 with DuckDB 2.0.0;
`pip check` passed. The initial dry run failed to produce queries because the
preview code imported TPCDI and required pandas, despite selecting TPC-DS.
Installing pandas 3.1.1 resolved this setup problem without changing upstream code.
It is explicitly pinned as a workaround, not a new project contribution.

The following command generated SQL for exactly queries 1, 3, and 8, plus schema
and configuration previews with no warnings. It did not create a benchmark dataset
or execute the workload:

```bash
benchbox run \
  --platform duckdb --benchmark tpcds --scale 1 \
  --phases power --queries 1,3,8 --seed 42 --iterations 1 \
  --platform-option memory_limit=4GB --platform-option threads=4 \
  --output results/raw/baseline-selection-20261124 \
  --dry-run results/raw/baseline-selection-20261124/preview-with-pandas \
  --non-interactive
```

The memory and thread settings describe a preview, not an established measurement
protocol. Check saved preview contents and warnings: the initial failing preview
still exited zero. Raw previews remain local under the ignored output directory.
The small check summary is in [`setup-check.json`](setup-check.json).

`baseline/upstream/` is reserved for an ignored local checkout. If a Git submodule
is selected instead, replace that ignore rule and document initialization commands.
Do not vendor third-party code without retaining its applicable license notices.

## First real SF1 smoke test

Executed on 2026-11-24 with unmodified upstream code. From the project root:

```bash
source .venv/bin/activate
export BENCHBOX_OUTPUT_DIR="$PWD/results/raw/smoke-sf1-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$BENCHBOX_OUTPUT_DIR"

timeout --signal=TERM --kill-after=15s 15m \
  benchbox run \
    --platform duckdb --benchmark tpcds --scale 1 \
    --phases generate,load,power \
    --queries 1,3,8 --seed 42 --iterations 1 \
    --platform-option memory_limit=4GB --platform-option threads=4 \
    --output data/smoke-sf1 --non-interactive \
    > "$BENCHBOX_OUTPUT_DIR/console.log" 2>&1
```

`timeout` bounds the whole process to 15 minutes; no individual query timeout is
configured. Generation reuses valid cached files when present. On the recorded
first run no dataset existed. `BENCHBOX_OUTPUT_DIR` sets the result/database root;
`--output` sets the generated-data location. Keep that variable set while inspecting
the run; `unset BENCHBOX_OUTPUT_DIR` clears it when finished.

Inspect the console and structured results:

```bash
tail -n 40 "$BENCHBOX_OUTPUT_DIR/console.log"
benchbox results
```

The recorded run is `smoke-sf1-20261124T100001Z`. Generated data is under
`data/smoke-sf1/tpcds_sf1/`; the database is under
`results/raw/smoke-sf1-20261124T100001Z/databases/tpcds_sf1/`.
This follows upstream's layout rather than the architecture's originally proposed
`data/` database location.

Verified outcomes:

- Exit zero; three query IDs passed one warmup and one measured iteration:
  six successful SQL executions, three measured.
- 24 benchmark tables plus generator metadata, totaling 19,557,376 rows.
  Read-only counts from all 25 tables match the upstream export.
- Database file: 306,720,768 bytes (292.51 MiB). Loading was reported as 7.038 seconds;
  whole-command wall time was 37.944 seconds, including generation and setup.
- Saved measured records: Q1 13.12003 ms, Q3 7.07535 ms, Q8 21.45239 ms.
  These individual smoke-test samples are not stable latency estimates.

The [JSON summary](../results/summaries/smoke-sf1-20261124.json) and
[CSV records](../results/summaries/smoke-sf1-20261124.csv) identify the raw result
and SHA-256. Local raw evidence includes environment, completion, console output,
the native result bundle, and independently read row counts.

Limitations to resolve before final experiments:

- The export reports zero generation duration despite actual generation. Treat
  generation duration as unavailable; instrument it separately in later runs.
- Console and exported timing summaries differ. The small summaries use exported
  measurement records, not the console headline.
- Warmup and measurement have separate upstream stream IDs and can use different
  query parameters. Two stream IDs do not imply concurrency. Throughput and
  maintenance were not run.
- CSV dialect-inference warnings were emitted during loading. No independent
  official answer-set comparison was performed.

To execute only queries against the existing database, specify its original run
root and omit generation/loading:

```bash
BENCHBOX_OUTPUT_DIR="$PWD/results/raw/smoke-sf1-20261124T100001Z" \
  benchbox run \
    --platform duckdb --benchmark tpcds --scale 1 --phases power \
    --queries 1,3,8 --seed 42 --iterations 1 \
    --platform-option memory_limit=4GB --platform-option threads=4 \
    --output data/smoke-sf1 --non-interactive
```

The query-only rerun command is for follow-up use and was not executed as part of
the recorded smoke test. Preserve its new result separately from the original.

## Full 99-ID SF1 coverage test

Run `coverage-sf1-20261124T102253Z` copied the existing smoke database into a new
run root, verified its SHA-256, and executed only the power phase. It did not
regenerate data or modify upstream SQL. All 99 template IDs were selected by
omitting `--queries`. IDs 14, 23, 24, and 39 have a/b parts: 103 executions per pass.

To reproduce the workload in a fresh run directory:

```bash
source .venv/bin/activate
export BENCHBOX_OUTPUT_DIR="$PWD/results/raw/coverage-sf1-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$BENCHBOX_OUTPUT_DIR/databases/tpcds_sf1"
cp --reflink=auto \
  results/raw/smoke-sf1-20261124T100001Z/databases/tpcds_sf1/tpcds_sf1_notuning_noconstraints.duckdb \
  "$BENCHBOX_OUTPUT_DIR/databases/tpcds_sf1/"

timeout --signal=TERM --kill-after=15s 15m \
  benchbox run \
    --platform duckdb --benchmark tpcds --scale 1 \
    --phases power --seed 42 --iterations 1 \
    --platform-option memory_limit=4GB --platform-option threads=4 \
    --output data/smoke-sf1 --non-interactive -v \
    > "$BENCHBOX_OUTPUT_DIR/console.log" 2>&1
```

The copy step assumes the local smoke database exists; a fresh clone must first
run the generation/load commands above and use that run's database path.
The recorded execution used a byte-identical copy verified before execution.
This reproducible workload command creates native logs/results; the project-specific
environment, completion, and row-count records were captured separately for the
recorded run and are also needed by the summary helper.

Inspect the saved run:

```bash
BENCHBOX_OUTPUT_DIR="$PWD/results/raw/coverage-sf1-20261124T102253Z" \
  benchbox results
```

Results: 103/103 parts passed warmup and 103/103 passed measurement, covering 99/99
template IDs with 206 successful execution records. No failures or timeouts were
observed. The 15-minute whole-command limit was not reached; no per-query timeout
was enforced. Both passes ran sequentially, with one measurement iteration.

All 25 stored table counts still match the result export, and the original smoke
database's checksum is unchanged. Reference-rowcount checks were skipped for all
206 executions due to parameter mismatch with the bundled reference answers.
This is execution coverage, not independent answer correctness or official compliance.

The [99-template table](../results/summaries/coverage-sf1-20261124-templates.csv),
[103-part records](../results/summaries/coverage-sf1-20261124.csv), and
[JSON summary](../results/summaries/coverage-sf1-20261124.json) retain the evidence.
The measured records sum to approximately 2.604 seconds of query time; this single
warm run is not a stable performance estimate. Generation/load phases were skipped,
so their zero durations in the native export do not describe new work.

To regenerate the small coverage reports from the recorded local evidence:

```bash
.venv/bin/python scripts/summarize_coverage.py \
  --run-dir results/raw/coverage-sf1-20261124T102253Z \
  --output-prefix results/summaries/coverage-sf1-20261124
```
