# Scripts

Future entry points for setup checks, experiment orchestration, validation,
execution, and analysis belong here. Reuse upstream commands first; implement only
missing capabilities identified by the audit.

## Layout advisor: candidate voting

`layout_advisor.py vote` reads a prepared run's frozen SQL and the fingerprinted
database's catalog. It proposes sort orders for one table; it does not modify data,
execute benchmark queries, build layouts, or choose a measured winner.

```bash
.venv/bin/python scripts/layout_advisor.py vote \
  --run-dir results/raw/runner-review-sf1-20261124 \
  --table store_sales \
  --top-columns 3 --max-pairs 2 \
  --output-dir "results/raw/advisor-votes-$(date -u +%Y%m%dT%H%M%SZ)"
```

The source run need not have been executed. Workload selection comes from its
manifest, not successful attempts or run history. Warmups/trials/retries therefore
do not multiply votes. The analyzer verifies manifest/SQL hashes and database
identity, reads the main-schema catalog, and resolves columns using the SQLGlot
fork bundled with pinned BenchBox. No separate parser package is required.
Only physical base tables in `main` can be targets; views are rejected.

For each query part and candidate column, count only its strongest signal:

| Signal | Points | Interpretation |
| --- | ---: | --- |
| Direct literal filter | 4 | Equality, range, literal IN list, or IS NULL on the target column |
| Filtered inner equijoin | 3 | Target key joins a table with a supported filter in that SELECT scope |
| Equijoin key | 1 | Weak locality candidate without a supported neighboring filter |
| GROUP BY / ORDER BY column | 0.5 | Weak locality signal, not an assumed runtime benefit |

Multiply that strongest signal by the query part's workload weight, then sum over
parts. Repeated predicates, aliases and overlapping roles do not add duplicate
points within a part. Weights are heuristic constants, not calibrated speedup or
selectivity estimates. Default weight is 1 per frozen SQL part, including a/b parts.

Optional `--weights path/to/weights.json` accepts a mapping such as
`{"3": 2, "13": 5}`. Unspecified parts retain weight 1; zero excludes a part;
unknown IDs, negative/nonfinite weights and an all-zero workload are rejected.
Use exact part IDs such as `14a`, not its parent template ID `14`.

Keys are ranked by descending score, then column name. Keep the original layout,
up to `--top-columns` single keys, and up to `--max-pairs` ordered pairs from those
keys. Pairs need positive query co-occurrence; strongest co-occurring unordered
pairs are selected first and both prefix orders are considered while budget permits.
The pair score is primary score plus 0.25 times secondary score, a proposal heuristic.

Output files:

- `column_votes.csv`: column ranks, scores, query IDs and per-role support counts.
- `candidate_votes.json`: full per-query evidence, diagnostics, weights and provenance.
- `layout_candidates.json`: proposed original/single/composite orders for the builder.

The output directory must be new. `recommended_layout` remains null and
`measured_layouts`/`measured` remain false until a later evaluation stage.
Score provenance includes input fingerprints, parser identity and advisor code hash.

Analysis is conservative: simple CTE/derived projections are followed; aggregates,
computed or set-operation outputs are not treated as pass-through columns. Scope
and alias identities are preserved. Outer/semi/anti/natural join inference, OR/NOT,
function-wrapped or subquery predicates, and cross-scope filter pushdown are skipped
and/or recorded as limits. Unused CTEs are not counted. Ambiguous or unresolvable
references produce diagnostics rather than guessed votes. Child SELECTs of set
operations are analyzed independently. A query that qualifies successfully can
still have substantial unsupported semantics; qualification is not full analysis.

The first SF1 integration qualified all 103 parts, with target signals in 67 parts.
Eight parts had no recorded limits and 95 had diagnostics. The top columns were
`ss_sold_date_sk` (146), `ss_store_sk` (61), and `ss_item_sk` (55). These scores
shortlist experiments only. The full evidence remains local in
`results/raw/advisor-votes-sf1-20261125-validated/`, with small summaries under
`results/summaries/`. No database or frozen SQL was changed.

BenchBox already supplies static workload-tuning profiles and sorting DDL. Our
current delta includes dynamic, inspectable voting from the actual frozen SQL and
supplied weights, followed by isolated construction and validation. SQL parsing and
sorting itself are existing capabilities. Timing experiments and final recommendation
remain pending.

## Layout advisor: isolated candidate construction

Build one candidate at a time using an existing vote directory:

```bash
.venv/bin/python scripts/layout_advisor.py build \
  --votes-dir results/raw/advisor-votes-sf1-20261125-validated \
  --candidate candidate-01 \
  --memory-limit 4GB \
  --output-dir results/raw/my-date-layout

# A separate copied control for later comparisons:
.venv/bin/python scripts/layout_advisor.py build \
  --votes-dir results/raw/advisor-votes-sf1-20261125-validated \
  --candidate original \
  --output-dir results/raw/my-original-layout

.venv/bin/python -m json.tool results/raw/my-date-layout/build.json
```

The output directory must be new and outside the source run and vote directories.
It contains `layout.duckdb` and `build.json`. The latter records source/candidate
hashes, sort keys, code/engine identity, construction settings, separate copy/rewrite/
validation durations, final file bytes and validation evidence. `measured` stays false;
construction durations are not benchmark-query timings.

The builder verifies frozen SQL and database fingerprints, then makes and verifies a
whole-database file copy. In the copy, it sorts the selected table into a temporary
table and transactionally deletes/reinserts its rows with `ASC NULLS LAST`, one thread
and insertion-order preservation. It retains the original table definition and views,
analyzes the target and checkpoints. It creates no index. Only one table changes.
The `original` candidate is a byte-identical copy without a rewrite or ANALYZE.

After closing the writer, read-only validation compares table/view/index definitions,
checks all table row counts, and runs exact bidirectional `EXCEPT ALL` on the target.
That checks values, NULLs and duplicate multiplicities; other tables were untouched
in the verified file copy. The source hash is checked again before publishing the
completed directory. An ordinary failure discards staging; a hard process kill can
leave a hidden staging directory, never a completed output directory.

This first builder accepts targets with NOT NULL/CHECK constraints, without indexes,
defaults or generated columns, and databases without foreign keys. Unsupported
schemas are rejected before copying rather than reconstructed with missing constraints.
The copied original can still be used without a rewrite. Sorting, a temporary table,
file copying and validation require additional disk/RAM; `--memory-limit` bounds
DuckDB's memory setting, not total process RSS or disk use. There is no build deadline.
File copying plus delete/reinsert retains allocator history, so final file size is
an observed artifact size, not a compact-layout storage estimate.

Ordered insertion is a construction request, not proof of useful pruning or speedup.
Exact data equality also does not independently validate benchmark answers. Next,
evaluate the same frozen workload on the copied control and candidate databases,
including repeated query timings, regressions and build cost, before selecting a winner.
The rewrite refreshes target statistics with ANALYZE while the byte-identical control
retains its original statistics. Evaluation must normalize that statistics policy
across layouts, or explicitly treat the change as a combined sorting/statistics treatment.

## Layout advisor: measured comparison

```bash
.venv/bin/python scripts/layout_advisor.py compare \
  --votes-dir results/raw/advisor-votes-sf1-20261125-validated \
  --output-dir results/raw/my-sf1-comparison \
  --rounds 6 --threads 4 --memory-limit 4GB --timeout-seconds 30 \
  --expected-workload-runs 100
```

This builds and validates every shortlisted layout, including the original. Separate
measurement copies receive ANALYZE on every physical table, so the control and sorted
candidates use the same statistics policy. The command then runs one full warmup and
one measured workload pass in a fresh worker for each candidate in each round. It
reuses the durable runner, frozen SQL and per-query deadlines. Settings match across
layouts; default six rounds rotate a seeded candidate permutation, balancing every
position once for a six-layout shortlist. Other round counts may not fully balance.
Query order is fixed. No OS cache flush or profiling is performed.

Inspect `comparison.json` for the pilot recommendation and rejection reasons, and
`query_comparison.csv` for per-query median latencies/regressions. `samples.json`,
`runs/round-XX/<candidate>/attempts.csv` and checksummed journals preserve each attempt.
`plan.json` records settings, order, source/code/software fingerprints and completion
status. `builds/` retains validated construction databases and `measurement-databases/`
retains the separate normalized copies. This uses extra disk space. Input vote files
remain unchanged: their `recommended_layout: null` still describes the voting stage.
`code-snapshot/` archives the advisor source matching the plan's code fingerprint.
Each prepared run must match its normalized database fingerprint before execution;
a changed database cannot silently become a new comparison input.

The workload metric is the median across rounds of the sum of query latency times
its declared frequency weight. Query regression checks use per-query medians. A new
layout must improve workload latency by at least 5%, have no positive-weight query
slower by more than both 25% and 2 ms, and recover its incremental build cost within
`--expected-workload-runs` (default 100). Among layouts passing those gates, minimize
median workload time plus incremental build cost divided by expected runs. The original
remains a valid winner. Build cost includes construction, exact validation, measurement
copy and statistics refresh; it is conservative end-to-end preprocessing cost.

Any missing/failed/interrupted/restarted round, invalid timing, incomplete query
coverage or result row-count mismatch prevents a final recommendation. Timeouts are
never substituted with their deadline or silently dropped. There are no automatic
retries in a comparison. On interruption, keep the evidence and use a new comparison
directory for a complete trial; resumed runs remain unsuitable for this comparison.

Recommendations are warm-cache pilots for the exact scale/workload/machine. The
gain threshold is not a significance test, result row counts are not an answer oracle,
and another scale or parameter seed needs its own validation. File bytes include
allocator history, so they are reported without a compact-storage ranking.

To repeat the pilot at a new scale, first generate/load a separate database through
BenchBox, then prepare new SQL with that scale, vote, and compare. The local SF2
pilot used these commands (use fresh directories when reproducing):

```bash
BENCHBOX_OUTPUT_DIR="$PWD/results/raw/layout-pilot-sf2-20261125" \
  .venv/bin/benchbox run --platform duckdb --benchmark tpcds --scale 2 \
  --phases generate,load --seed 42 \
  --platform-option memory_limit=4GB --platform-option threads=4 \
  --output data/layout-pilot-sf2 --non-interactive

.venv/bin/python scripts/run_benchmark.py prepare \
  --database results/raw/layout-pilot-sf2-20261125/databases/tpcds_sf2/tpcds_sf2_notuning_noconstraints.duckdb \
  --run-dir results/raw/advisor-source-sf2-20261125 \
  --queries all --seed 42 --scale 2

.venv/bin/python scripts/layout_advisor.py vote \
  --run-dir results/raw/advisor-source-sf2-20261125 --table store_sales \
  --output-dir results/raw/advisor-votes-sf2-20261125

.venv/bin/python scripts/layout_advisor.py compare \
  --votes-dir results/raw/advisor-votes-sf2-20261125 \
  --output-dir results/raw/advisor-compare-sf2-20261125 \
  --rounds 6 --threads 4 --memory-limit 4GB --timeout-seconds 30 \
  --expected-workload-runs 100
```

The recorded generation/load command was additionally bounded by a 15-minute
whole-command timeout and completed in approximately 80 seconds. SF2 is an
exploratory scale: BenchBox warns that it is not a standard published TPC-DS scale.
It is not the final reference scale. SF2 voting produced the same six physical sort
choices as SF1; SQL is frozen separately for each scale. Compare gains relative to
each scale's original, rather than pooling their latencies.

Recorded results: six layouts/six rounds at both SF1 and SF2, 14,832 successful
executions in total. Date/item sorting had the lowest medians (about 20% faster at
SF1, 14% at SF2), but per-query regression gates rejected it at both scales. The
pilot recommendation is original for both. Round ranges show considerable variation;
do not treat these gains or observed regressions as established causal effects.
The small [combined summary](../results/summaries/advisor-comparison-pilots-20261125.json)
and per-query CSVs are versionable; full journals, builds and comparison JSONs remain
local under `results/raw/advisor-compare-sf{1,2}-20261125/`.

## Layout advisor: regression and held-out parameter follow-ups

Use the measured pilot's two fixed, fingerprinted measurement databases. This does
not rebuild, re-vote, change statistics, alter the parent report or relax its rules.

```bash
.venv/bin/python scripts/layout_advisor.py followup \
  --pilot-dir results/raw/advisor-compare-sf1-20261125 \
  --output-dir results/raw/my-sf1-regression-check \
  --mode regression --query-ids 19,37 --rounds 20 --trials 3

.venv/bin/python scripts/layout_advisor.py followup \
  --pilot-dir results/raw/advisor-compare-sf2-20261125 \
  --output-dir results/raw/my-sf2-regression-check \
  --mode regression --query-ids 19,37,90,91 --rounds 20 --trials 3

.venv/bin/python scripts/layout_advisor.py followup \
  --pilot-dir results/raw/advisor-compare-sf1-20261125 \
  --output-dir results/raw/my-sf1-heldout-seed123 \
  --mode holdout --workload-seed 123 --rounds 8
```

Repeat the last command with the SF2 parent and a new output directory for SF2.
The candidate defaults to `candidate-04` (date/item), fixed from the initial pilot
before inspecting validation results. Only that candidate and the original are tested.
Resources, deadlines, query weights, gain/regression thresholds and expected workload
repeat count come from the parent pilot. Reuse includes the original construction
cost in amortization; preprocessing is not treated as free merely because copies exist.

Regression mode selects exact frozen query parts from the parent seed. Each of 20
paired blocks uses a fresh reader per layout, one selected-query warmup, then three
measured passes. Alternating layout order balances both positions. Reduce three
within-connection measurements to one block median before comparing 20 paired blocks.
The diagnostic gate is the unchanged parent 25%/2ms threshold. A slowdown is labelled
`reproduced` when aggregate medians breach the gate and at least 80% of blocks do;
`not_reproduced` when the aggregate does not and at most 20% of blocks do; otherwise
`inconclusive`. These descriptive labels are not significance tests. No workload
recommendation is made from this selected-query diagnostic (`recommended_layout: null`).

Q37 (both scales), Q90 and Q91 do not reference `store_sales`; Q19 does. They provide
controls for noise affecting unrelated queries versus a query that uses the sorted
table. Targeted warmup/cache context differs from a full workload, so absence of a
targeted regression alone cannot overturn the original full-workload decision.

Holdout mode generates a new complete workload at seed 123 and the parent's SF,
freezes it once, verifies SQL actually changed, and runs eight paired rounds with
one full warmup and one measurement per reader. It uses the existing recommendation
rules without another candidate search. The report is validation of this fixed pair
on one new parameter seed, not global optimality or an independent answer oracle.

Each new directory contains `plan.json`, `source-run/` with frozen SQL, `runs/`,
`samples.json`, `query_comparison.csv`, `followup.json` and `code-snapshot/`. Parent
pilots and databases remain unchanged. Failed/incomplete/restarted runs or output
row-count mismatches prevent findings. Use a fresh directory after an interruption.

## Recoverable execution layer

`run_benchmark.py` is the project's execution/recovery extension. The implementation
is in `recoverable/`. It reuses BenchBox to generate SQL, freezes it, and executes
read-only queries in a separate DuckDB worker. It does not generate or load data.
The initial implementation targets Linux and the pinned project environment.

Prepare a new run using the local SF1 database (from the repository root):

```bash
.venv/bin/python scripts/run_benchmark.py prepare \
  --database results/raw/smoke-sf1-20261124T100001Z/databases/tpcds_sf1/tpcds_sf1_notuning_noconstraints.duckdb \
  --run-dir results/raw/my-first-recoverable-run \
  --queries 1,3,8 --seed 42 --scale 1 \
  --threads 4 --memory-limit 4GB --timeout-seconds 30 \
  --warmups 1 --trials 3 --mode coverage

.venv/bin/python scripts/run_benchmark.py run \
  --run-dir results/raw/my-first-recoverable-run
```

Use `--queries all` for all 99 template IDs / 103 parts. Multipart IDs always expand
to a/b parts. Preparation parses SQL but does not execute the workload. A run folder
must be new; prepare refuses to overwrite an existing folder.

Recovery and inspection:

```bash
# Run tasks that never finished; terminal errors/timeouts are left for explicit retry.
.venv/bin/python scripts/run_benchmark.py resume \
  --run-dir results/raw/my-first-recoverable-run

# Retry failed attempts, retaining the original outcomes and the changed deadline.
.venv/bin/python scripts/run_benchmark.py retry \
  --run-dir results/raw/my-first-recoverable-run \
  --queries 1 --timeout-seconds 60

.venv/bin/python scripts/run_benchmark.py status \
  --run-dir results/raw/my-first-recoverable-run
```

Omit retry's `--queries` to retry all failed task slots. Use frozen part IDs such as
`14a,14b` for multipart queries. Successfully completed tasks are not retried.
Each warmup/trial/query slot has its own history; retrying one does not replace
any other slot. Retry cannot change SQL, data, seed, threads, or memory. To change
those inputs, prepare a new run. `resume` does not silently rewarm a fresh worker:
it records a new segment and the run loses uninterrupted-performance eligibility.

Files in each ignored local run directory:

| File | Purpose |
| --- | --- |
| `manifest.json` | Immutable database, runtime/code fingerprints, settings and workload metadata |
| `workload/*.sql` | Frozen SQL with verified hashes; identical across repeats/retries |
| `attempts.jsonl` | Authoritative append-only, checksummed start/outcome and lifecycle events |
| `state.json` | Atomic progress snapshot rebuilt from the journal |
| `attempts.csv` | Derived history containing every attempt, timestamp, status and latency |
| `report.json` | Latest task outcomes and uninterrupted-performance eligibility |
| `console.log` | Human-readable execution messages |

The coordinator catches Ctrl-C/SIGTERM cooperatively at safe boundaries. A timeout
stops the worker, records `TIMEOUT`, and restarts a connection for later queries.
SQL errors and worker crashes are also recorded, with a fresh worker afterward.
On Linux, parent-death cleanup kills a busy worker even if the coordinator receives
SIGKILL. An unmatched durable start is marked `INTERRUPTED` on the next resume.
An uncertain attempt may execute again; this is not an exactly-once guarantee.

An incomplete final journal fragment is archived before repair. Invalid committed
records cause a hard stop. Only one writer may execute/resume/retry a run at once.
Never edit the manifest or SQL to force a resume. `status` reads history without
executing queries and can inspect an old runtime; execution requires matching
database bytes, code and software fingerprints.

Exit codes: `0` means all task slots succeeded; `1` means failures/unfinished work
remain; `2` means an input/integrity/coordinator error; `130` means interruption.
`status` exits zero after a valid inspection regardless of query outcomes.

### Timing and interpretation

`elapsed_ms` measures worker SQL execution and full batched result consumption.
It excludes connection startup, journal writes and IPC. `dispatch_wall_ms` also
includes coordinator communication and, on timeout, worker cleanup. Timeouts and
interrupted attempts have no completed latency (`elapsed_ms` is null), rather than
being represented as successful executions equal to their timeout budget.

SQL/parameters are frozen across repetitions; this intentionally differs from
BenchBox's stream-dependent warmup/measurement parameters. Our fetch/timing policy
also differs from its adapter's timing policy. These integration runs do not make
an apples-to-apples SQL-speed claim against the earlier native BenchBox run.

`--mode performance` enables structural eligibility checks. A run qualifies only
when every task succeeds in one original invocation and one worker segment with
no retries/restarts. The default coverage mode never claims performance eligibility.
Even an eligible run still needs the final project's cache/repetition protocol and
independent answer validation. Profiling, automatic data generation, result-value
comparison, external-file fingerprinting and cross-platform support are outside
this first implementation. Custom workloads should depend on the fingerprinted
database; external inputs are not covered by its compatibility guarantee.

For controlled fixtures, `prepare --workload path/to/queries.json` accepts a JSON
list of `{"id": "example", "sql": "SELECT 42"}` objects instead of generating through
BenchBox. Exactly one SELECT is required per entry. Fixtures are separate from the
official benchmark workload and are identified as `provided_sql` in the manifest.

### Review and verification

```bash
.venv/bin/python -m unittest discover -s tests -v

.venv/bin/python scripts/run_benchmark.py status \
  --run-dir results/raw/runner-review-sf1-20261124

.venv/bin/python scripts/run_benchmark.py status \
  --run-dir results/raw/runner-review-recovery-20261124
```

The first review folder contains 206 successful SF1 attempts (103 parts, one warmup
and one measurement). The second contains a separate controlled fixture:
`SUCCESS, TIMEOUT, SUCCESS`, followed by an explicit successful retry of `slow`.
Its original timeout is still present, and its performance eligibility is false.
These are local review artifacts, excluded from Git.

The integration tests use temporary small databases and real DuckDB processes to
exercise deadlines, SQL errors, worker death, SIGTERM/SIGKILL, resume, retries,
fingerprint guards, concurrent writers, and journal recovery. They also inject a
signal during a durable save to verify the interruption boundary.

## Coverage report extraction

`summarize_coverage.py` reads saved BenchBox schema 2.4 results for one warmup and
one measurement iteration. It produces a 103-part CSV, a 99-template coverage CSV,
and a JSON summary without running queries. Inputs also include the locally captured
`environment.json`, `completion.json`, `dataset-validation.json`, and console log.

```bash
.venv/bin/python scripts/summarize_coverage.py \
  --run-dir results/raw/coverage-sf1-20261124T102253Z \
  --output-prefix results/summaries/coverage-sf1-20261124
```

Raw inputs remain local and must be available to regenerate the small summaries.
Missing parts are marked `NOT_RUN`; native statuses and error messages are retained.
This extraction helper is not claimed as a novel upstream capability.

Do not depend on the current shell's activated environment in automation: use the
documented environment or `.venv/bin/python`.
