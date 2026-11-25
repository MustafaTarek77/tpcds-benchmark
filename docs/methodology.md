# Measurement methodology

Status: draft protocol for final experiments. An SF1 three-query smoke test has
completed; its results verify execution rather than final performance conclusions.

- Select a feasible reference scale using measured generation, storage, memory,
  spill, and execution constraints. Choose the three smaller supported scales near
  0.1, 0.2, and 0.5 times the reference and document deviations.
- Hold engine version, query set, thread count, memory limit, concurrency, timeout,
  query ordering, and cache/warmup policy consistent across comparable runs.
- Record source and upstream commits, machine metadata, generator provenance,
  requested scale, row counts, database size, and generation/loading duration.
- Time each query through complete result retrieval. Separate profiling overhead
  from ordinary measurements and generation/loading time from query execution.
- Record query ID, parameters/seed, trial, status, duration, and failure reason.
  Treat timeout and failure counts explicitly when aggregating results.
- Decide the repeat count, warmup/cache policy, timeout enforcement, and validation
  checks after the baseline audit, before collecting reportable measurements.
- Preserve raw records and derive summaries and figures reproducibly. Report
  limitations and compare only equivalent workloads and conditions.

See [the flow](architecture.md) for artifact locations and lifecycle.

## Lessons from the first smoke test

The first run used 4 DuckDB threads, a 4 GB memory limit, one warmup iteration and
one measured iteration. Data generation used upstream's own observed parallelism
of 16. OS caches were not flushed. A 900-second whole-process timeout was applied;
no per-query timeout was configured.

Upstream uses distinct stream IDs for warmup and measurement, which can change
query parameters. Query-template IDs and a base seed alone do not imply identical
SQL across trials. Retain actual SQL/parameters when defining the final workload.

The exported generation duration was zero despite actual generation, so it is
unavailable as a measured value. Console/export timings also differ; the smoke
summary uses saved measured query records. Measure generation separately and
resolve timing semantics before collecting reportable scaling results.

## Recovery extension measurements

The extension records every attempt separately, with phase, trial, query, invocation
and worker-segment IDs. SQL and parameters are frozen across repetitions. This
differs from native BenchBox stream parameterization, so historical native latencies
are not treated as identical-workload before/after timing measurements.

Retries never replace original errors/timeouts in the evidence. A completed retry
can finish coverage, but cannot repair an interrupted performance trial. New worker
connections after timeout/error/interruption are marked as new segments; the runner
does not silently equate their cache state with an uninterrupted trial.

Worker `elapsed_ms` includes execution and complete batched result retrieval, excluding
startup, IPC and durable logging. Timeout records have a deadline and dispatch wall
duration but no completed query latency. Integration/fault-injection checks validate
the software's recovery behavior; final performance experiments still require a
consistent cache policy, repeated full trials, and independent answer checks.
