# Architecture and execution flow

Status: execution design. The pinned baseline has generated/loaded SF1 and executed
all 99 query IDs, expanding to 103 parts per pass. The recovery extension is
implemented locally for review. Independent answer validation and multi-scale
execution remain pending.

## Boundaries

- **Engine:** DuckDB and its official TPC-DS extension provide database execution
  and generation/query capabilities where appropriate for the baseline.
- **Upstream baseline:** a separate public implementation, pinned to a commit,
  provides the starting workflow. Its original behavior must be reproduced first.
- **Project additions:** local orchestration, validation, or analysis address only
  gaps demonstrated by the baseline audit. They are identified separately in the report.

This is a local batch workflow using persistent DuckDB files. Python can handle
configuration, execution, and analysis. The baseline may supply shell scripts or
other tooling; reuse those where practical.

## Main flow

```mermaid
flowchart TD
    A[Course requirements and TPC-DS specification] --> B[Audit and pin upstream baseline]
    B --> C[Reproduce a small baseline run]
    C --> D[Identify gaps and finalize experiment protocol]
    D --> E[Experiment configuration and machine metadata]
    E --> F[Generate and load one isolated dataset per scale]
    F --> G[Validate schema, row counts, and selected workload]
    G --> H[Execute fixed workload with defined warmups and trials]
    H --> I[Save query outcomes, timings, errors, and run manifest]
    I --> J[Analyze comparable runs and scaling behavior]
    J --> K[Tables, figures, PDF report, and reproduction ZIP]
    C --> L[Capacity trials to choose feasible reference scale]
    L --> E
```

## Modules and ownership

| Location | Responsibility | Main output |
| --- | --- | --- |
| `docs/` | Requirements, baseline audit, decisions, protocol | Reviewable research and methodology |
| `baseline/` | Upstream URL, exact commit, license, setup evidence | Traceable starting implementation |
| `experiments/` | Describe scale, workload, seed, trials, and settings | Versioned configuration |
| `scripts/` | Invoke baseline and implement proven missing capabilities | Reproducible commands |
| `data/` | Hold isolated databases and generation scratch space | Local datasets |
| `results/raw/` | Preserve detailed measurements and manifests | Local CSV/JSON evidence |
| `results/summaries/` | Aggregate results from raw evidence | Small tables and analysis outputs |
| `report/` | Explain methods, findings, limitations, and attribution | Report sources and figures |

## Experiment lifecycle

1. Resolve the pinned software versions and configuration; assign a unique run ID.
2. Record CPU, RAM, OS, available storage, source commit, upstream commit, and engine settings.
3. Generate/load a dataset into its own database. Log generation/loading duration,
   actual row counts, requested scale, and file size separately from query timing.
4. Validate the dataset and workload before starting measurements. Record validation
   failures and do not treat an invalid dataset as a successful experiment.
5. Apply the protocol's warmup, cache, query-order, timeout, and concurrency rules.
   Fetch query results to completion before stopping the query timer.
6. Persist each query's ID, trial, elapsed time, outcome, and error/timeout reason.
   Preserve failures rather than dropping them from aggregates.
7. Derive summaries from saved records and link figures to their inputs and run IDs.

Use the same workload and settings across scales. A benchmark run must record any
deviation. Reusing cached data requires validation; reruns must not overwrite prior
evidence. Timeout enforcement and recovery are implementation decisions still to
be resolved after the baseline audit.

## Data and version control

Version source, dependency pins, configurations, provenance, documentation, and
small selected summaries/figures. Keep environments, generated datasets, temporary
files, and detailed raw runs local using `.gitignore`. Retain raw evidence locally;
document its run IDs and archive location when producing the report.

Suggested future local paths (not implemented commands):

```text
data/sf1/warehouse.duckdb
data/sf1/tmp/
results/raw/<run-id>/manifest.json
results/raw/<run-id>/queries.csv
results/summaries/<experiment-id>.csv
```

The final four scale values, measurement settings, configuration schema, scripts,
remain pending. Completed smoke and full-coverage runs use upstream's database
placement under their run roots; see `baseline/README.md`.

## Recoverable execution implementation

This extension reuses BenchBox's SQL generation and an existing database. It owns
execution control and recovery, not dataset generation or an alternative SQL engine.

```mermaid
flowchart LR
    B[BenchBox SQL generation] --> M[Frozen SQL and manifest]
    M --> C[Coordinator with writer lock]
    C --> W[Isolated persistent worker]
    W --> D[Read-only DuckDB database]
    W --> C
    C --> J[Append-only attempt journal]
    J --> S[Derived state, CSV and report]
    C --> T[Deadline: stop worker and start new segment]
    T --> W
```

- `scripts/recoverable/storage.py`: atomic snapshots, fsync-backed journal,
  sequence/checksum validation, partial-tail archiving, and a single-writer lock.
- `scripts/recoverable/worker.py`: process isolation, execute/fetch timing,
  coordinator deadlines, cleanup, and Linux parent-death handling.
- `scripts/recoverable/runner.py`: immutable workload/database/runtime fingerprints,
  warmup/trial scheduling, attempt replay, explicit retries, and eligibility rules.
- `scripts/run_benchmark.py`: prepare, run, resume, retry and status commands.

The coordinator records a start before dispatch and an outcome after completion.
SIGINT/SIGTERM handlers request a stop; the coordinator acts only at safe checkpoints,
so a Python signal cannot split a durable save and its in-memory bookkeeping.
SIGKILL/power-loss recovery uses committed records and archives an incomplete final
fragment. Unmatched starts become interrupted attempts. An uncertain query can run
again; exactly-once execution is not claimed.

Only failed task slots are eligible for explicit retry. Resume handles pending or
interrupted slots without replacing earlier outcomes. Manifest/SQL/software/code
or database mismatches prevent execution. Retries retain their own deadline and
timestamps while the original manifest stays immutable.

Connection restarts create new segment IDs. Coverage completion may span segments;
an uninterrupted-performance comparison may not. The report distinguishes latest
task completion from the complete attempt history. Structural eligibility is not
proof of answer correctness or cache equivalence.

See [runner commands and review artifacts](../scripts/README.md#recoverable-execution-layer).
