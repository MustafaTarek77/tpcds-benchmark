# Architecture and execution flow

Status: execution design. The pinned baseline has generated/loaded SF1 and executed
all 99 query IDs, expanding to 103 parts per pass. The recovery extension is
implemented locally for review. Independent answer validation and multi-scale
execution remain pending.

The advisor's candidate-voting stage is implemented. Candidate construction,
equivalence checks, measured layout selection and large-scale validation are pending.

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

## Layout advisor candidate voting implementation

```mermaid
flowchart LR
    F[Frozen SQL and verified manifest] --> A[Scope-aware SQL analysis]
    D[Read-only database catalog] --> A
    W[Query weights] --> V[Deduplicated strongest-signal votes]
    A --> V
    V --> C[Original plus bounded single-key and ordered-pair candidates]
    A --> E[Per-query evidence and unresolved diagnostics]
    C --> P[Isolated copy and one-table ordered rewrite]
    P --> B[Catalog, row counts and exact target bag validation]
    B --> N[Measurement copies: ANALYZE all tables]
    N --> M[Rotated rounds: warmup and measured frozen workload]
    M --> R[Regression and amortization gates: pilot recommendation]
```

`scripts/advisor/voting.py` resolves references against the physical schema and
analyzes active SELECT scopes. It tracks alias instances, follows simple pass-through
projections, and restricts filtered-join propagation to a single inner-join scope.
Unsupported or ambiguous lineage does not become inferred filter evidence.

The column score is the sum of each query part's weight times its strongest role:
direct literal filter 4, filtered inner equijoin 3, plain equijoin 1, grouping/ordering
0.5. Duplicate references and role overlap within one part do not multiply votes.
Frequency is therefore the number/weight of distinct relevant workload parts, not
the number of syntax occurrences or recorded attempts.

The shortlist keeps the original and the top single keys. Ordered pairs require
co-occurrence in a workload part and consider both prefix orders within a small
budget. The votes are transparent proposal heuristics, not predictions of physical
pruning, speedup or a globally optimal layout.

`scripts/layout_advisor.py` reads the source manifest, verifies SQL/database hashes,
loads catalog metadata read-only, and writes fresh JSON/CSV analysis artifacts.
It uses pinned BenchBox's bundled SQLGlot fork and records its identity. It never
changes the prepared run or benchmark database. This separation also leaves existing
recovery-run code fingerprints unchanged.

Existing BenchBox tuning profiles contain checked-in candidates and query counts.
Our voting stage derives its evidence from the actual selected SQL and weights.
BenchBox's parsing/generation and existing sorted-table DDL remain upstream features.

`scripts/advisor/building.py` consumes a matching shortlist and detailed vote report.
It checks the original frozen inputs again and copies the database into a fresh staged
directory. A transactional ordered rewrite retains the target definition and dependent
views. Read-only validation checks the logical catalog, counts for every table, and
bidirectional `EXCEPT ALL` for the rewritten table. It publishes the completed database
and provenance in `build.json` only after validation and a second source hash check.

Rewrites initially support NOT NULL/CHECK targets without indexes/defaults, in databases
without foreign keys. The original candidate is a byte-identical copied control.
Build settings use one thread and insertion-order preservation; query experiment
settings are recorded separately. Data equality, build time and observed file
bytes are recorded before measurement.
The copied allocator history makes file bytes an artifact size rather than a compact
storage estimate. See [builder commands and limits](../scripts/README.md#layout-advisor-isolated-candidate-construction).

`scripts/advisor/evaluation.py` builds every candidate and normalizes statistics on
separate measurement copies. It reuses `recoverable.runner` for fresh uninterrupted
performance runs, with one warmup and one measurement per layout per round. Rotating
the layout order reduces systematic position bias. Frozen SQL, settings, attempt
journals and code/database fingerprints remain attached to the results.

The evaluator reports median weighted workload totals, per-query regressions and
amortized preprocessing costs. Incomplete rounds or output-count mismatches prevent
recommendations. Otherwise it selects a pilot winner subject to gain/regression/cost
gates, with the original as a valid result. Recommendations belong in the new
comparison artifact; the original voting report remains an unmeasured proposal.
See [comparison protocol](methodology.md#layout-comparison-pilot-protocol).
