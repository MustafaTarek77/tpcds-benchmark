# Scripts

Future entry points for setup checks, experiment orchestration, validation,
execution, and analysis belong here. Reuse upstream commands first; implement only
missing capabilities identified by the audit.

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
