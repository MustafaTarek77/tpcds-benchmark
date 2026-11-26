# Baseline assessment

## Selection

Select **[BenchBox-dev/benchbox](https://github.com/BenchBox-dev/benchbox)**,
release `v0.5.1`, commit `91d357a1a2e4a6f327e7f14717c98470e3aa2f79`
(commit dated 2026-11-13). Selection audit: 2026-11-24.
The machine-readable pin is [`baseline/upstream.json`](../baseline/upstream.json).

BenchBox supplies a reusable TPC-DS workflow, a DuckDB adapter, explicit source
licensing, and experiment controls. Restrict our use to TPC-DS on local DuckDB.
Prefer the released snapshot to the moving `develop` branch. Selection does not
establish correctness or query coverage. A subsequent SF1 smoke test executed
queries 1, 3, and 8 successfully, followed by all 99 IDs in the full-coverage run.
Independent answer correctness remains pending.

## Candidate comparison

Both repositories were cloned and their actual code inspected.

| Criterion | GEizaguirre/duckdb-tpc | BenchBox v0.5.1 |
| --- | --- | --- |
| Audited commit | `05e60cce47d4f0b25b4e8618e95a12e022ef17e9` | `91d357a1a2e4a6f327e7f14717c98470e3aa2f79` |
| Commit date | 2026-03-23 | 2026-11-13 |
| License | No license file found; GitHub reports no recognized license | Python project is MIT; TPC tools carry a separate EULA and notices |
| Environment | Bash and DuckDB CLI; bundled Linux x86-64 generator | Python >=3.11,<3.15; DuckDB extra >=1.5.0,<3.0.0; bundled platform tools |
| Data generation | Script hard-codes SF1; binary provenance/version needs investigation | Bundled dsdgen reports 4.0.0; wrapper and documented patches |
| Queries | 99 SQL files; runner replaces backticks with double quotes | Query manager accepts IDs 1–99, seeds, scale, streams, variants, and dialect |
| Scale control | Edit hard-coded scripts and paths | CLI scale option; sub-SF1 generator patches on Linux |
| Outcomes/timing | Console output; stops on first failure; no structured per-query timing in inspected runner | Structured results, query outcomes, warmup and repetitions |
| Maintenance/concurrency | Absent from inspected TPC-DS scripts | Dedicated maintenance and concurrent throughput implementations |
| Tradeoff | Small codebase, but licensing and reproducibility gaps | Larger code/dependency footprint; obvious improvements often already exist |

Additional search leads screened through GitHub metadata:
`hieunm44/dw-tpcds-duckdb`, `epfl-AMA/tpcds-duckdb-dockerized`, and
`Phuonghoang0268/TPC_DS_DUCKDB`. None returned a recognized license; these were
not selected or fully audited. Public visibility alone does not resolve reuse terms.

## Pinned source evidence

GEizaguirre's [tree](https://github.com/GEizaguirre/duckdb-tpc/tree/05e60cce47d4f0b25b4e8618e95a12e022ef17e9)
contains the inspected `generate_data_tpc-ds.sh`, `import_tpc-ds.sh`,
`run_queries_tpc-ds.sh`, and `queries-tpc-ds/` files.

BenchBox evidence at the selected revision:

- [License](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/LICENSE) and
  [Python/dependency metadata](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/pyproject.toml).
- [Query parameters](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/tpcds/queries.py) and
  [power-test configuration/results](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/tpcds/power_test.py).
- [Maintenance implementation](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/tpcds/maintenance_test.py) and
  [throughput implementation](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/tpcds/throughput_test.py).
- [Generator patches](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/_sources/tpc-ds/PATCHES.md) and
  [bundled-tool notices](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/_binaries/tpc-ds/linux-x86_64/NOTICE.txt).

Maintenance, concurrency, and per-query timeouts are source-level observations,
not locally demonstrated coverage. Query execution is demonstrated for all 99 IDs
in the full-coverage test; stored table counts were independently read from DuckDB.
Both bundled Linux tool help
commands reported version 4.0.0. Generator patches belong to upstream and must be
identified in the report. Preserve MIT attribution and separate TPC tool notices
when redistributing applicable code/tools.

## Engine versus baseline

DuckDB 2.0.0 and its official tpcds extension remain installed. BenchBox's TPC-DS
path uses its own bundled dsdgen/dsqgen integration and DuckDB adapter. Substituting
the extension's data or fixed queries would change the baseline. Record the actual
generator, SQL, seed, and adaptations; keep measurements from these two paths distinct.

## Contribution implications

### Observed setup evidence

Installation from the selected commit succeeded on Python 3.12.3 with DuckDB 2.0.0;
`pip check` passed. A dry run with only the DuckDB extra produced no queries and
warned about missing pandas: `_get_benchmark_instance` in
[`benchbox/core/dryrun.py`](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/dryrun.py)
imports TPCDI alongside other benchmarks. The CLI still exited zero.
Adding pandas 3.1.1 produced previews for exactly queries 1, 3, and 8 with no warnings.
This is a documented setup workaround, not an upstream code change or a TPC-DI experiment.
See [commands and check summary](../baseline/README.md#verified-setup-and-preview).

The optional-dependency import and misleading successful exit are concrete
candidate defects to address later. Assess their importance and scope before
selecting them as the main course contribution. The subsequent SF1 run generated
and loaded data, then passed queries 1, 3, and 8 with one warmup and one measured
iteration. See [the smoke-test commands and results](../baseline/README.md#first-real-sf1-smoke-test).
Independent answer-set equivalence remains unverified.

The subsequent full-coverage run `coverage-sf1-20261124T102253Z` reused an isolated
copy of the SF1 database. All 99 IDs, expanded into 103 parts, passed both warmup
and measurement. The result contains 206 successful records and zero failures.
It also logs 206 skipped reference-rowcount checks because stream-seeded parameters
differ from reference-answer parameters. Execution success therefore does not
establish independent answer correctness. See
[the coverage summary](../results/summaries/coverage-sf1-20261124.json).

### Selected extension

Query logging, JSON output, repetitions, query seeds, multi-scale commands,
maintenance, and concurrency are already upstream capabilities. Using them is not
a new implementation contribution.

The selected contribution is a **fault-tolerant execution layer**. In the audited
[`power_test.py`](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/tpcds/power_test.py),
the timeout setting is accepted/stored but is not enforced in the query loop.
The inspected power-test path also does not provide the durable per-attempt replay
and resume behavior implemented here. This is a scoped comparison against the
pinned TPC-DS execution path, not a claim about every component or later release.

Our extension freezes generated SQL, executes it in a separately controlled worker,
enforces per-query deadlines, commits start/outcome events, and supports explicit
resume/retry while keeping original attempts. Fingerprints prevent accidental reuse
with changed data, SQL, settings, code or runtime versions. Recovery segmentation
prevents a resumed workload being labeled an uninterrupted performance trial.

The before/after demonstration is operational: injected timeouts, worker death,
coordinator interruption/restart, preservation of completed outcomes, and safe
continuation/retry. No SQL-speed improvement is claimed. BenchBox remains credited
for query/data generation and the original workload. See [the implementation and
review guide](../scripts/README.md#recoverable-execution-layer) and
[verification summary](../results/summaries/runner-review-20261124.json).

### Advisor candidate-voting delta

BenchBox also supplies static
[`workload_profiles.py`](https://github.com/BenchBox-dev/benchbox/blob/91d357a1a2e4a6f327e7f14717c98470e3aa2f79/benchbox/core/tuning/workload_profiles.py)
models and a checked-in `profiles/tpc.yaml` containing candidate columns, roles and
query counts. Its DuckDB DDL generator already turns configured sort keys into SQL.
Neither parsing infrastructure nor sorted-table construction is claimed as our invention.

Our candidate-voting stage derives per-query evidence from the actual frozen SQL,
resolves supported alias/projection scopes against the database catalog, applies
explicit query weights, and creates a bounded original/single/composite shortlist
with diagnostics and fingerprints. It does not read the checked-in profile as its
voting evidence. The first integration qualified 103 parts and found target signals
in 67 parts; 95 parts had recorded analysis limits. Votes are not a measured
recommendation. Candidate construction and equivalence checks are now implemented
as a separate stage: verified database copy, schema-preserving ordered rewrite and
exact bidirectional EXCEPT ALL on the target. The comparison stage now normalizes
statistics on separate copies and reuses the durable runner for repeated frozen-SQL
trials, applying workload-gain, regression and amortization gates. SF1/SF2 pilots
completed 14,832 successful query executions. Date/item sorting had the lowest
median totals but exceeded the regression gate, retaining the original recommendation.
This is a measured pilot with observed variability, not proof of significance or
transfer to the final scales. See [the advisor guide](../scripts/README.md#layout-advisor-measured-comparison).
