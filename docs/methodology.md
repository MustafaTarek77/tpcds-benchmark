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

## Layout comparison pilot protocol

The advisor's `compare` command uses a fresh, validated build of each shortlisted
layout and separate copies with ANALYZE applied to every table, including the original.
One warmup workload and one measured workload run in each fresh worker, with six
rounds by default. Candidate order is a seeded permutation rotated across rounds;
six candidates/six rounds balance each execution position once. Query order stays
fixed, SQL is identical within a scale, and threads/memory/deadlines are identical.
There is no OS cache flush. The result describes this warm-cache protocol only.

Aggregate each round's weighted query times, then take the median of those round
totals. Report the range and individual round values as well as per-query medians.
The original is the control. Gates require >=5% workload gain, no query regression
exceeding both 25% and 2 ms, and amortization over the declared expected repeat count.
Choose the lowest amortized cost among eligible layouts; retain original if no
candidate qualifies. Missing or failed rounds prevent a recommendation entirely.
Build cost includes copying, sorting, validation and statistics normalization, with
the common original preprocessing cost subtracted before amortization.

Exact target bag equality is checked before timing; output row counts are compared
across layouts/rounds. Result values and independent official answers remain unchecked.
No significance or transfer claim follows from the 5% heuristic. Validation at another
SF uses separate within-scale comparisons, not direct cross-scale latency ratios as
evidence of layout gain. Pilot scales do not establish the final feasible reference SF.

## Regression confirmation and held-out validation protocol

Predeclare two fixed layouts: original and date/item (`candidate-04`), selected from
the seed-42 pilot. Reuse the normalized measurement copies with fingerprint checks;
do not modify statistics, resource settings, weights or recommendation thresholds.
Targeted checks use 20 paired blocks and three measured selected-query repetitions
per layout/reader, after one selected-query warmup. Alternate layout order; summarize
within-reader repeats as a block median to avoid counting them as independent blocks.
SF1 checks Q19/Q37; SF2 checks Q19/Q37/Q90/Q91. Q19 uses the target table; Q37/90/91
do not. Their observed plan differences/equality are recorded separately with EXPLAIN.

Confirm a targeted slowdown descriptively only if the existing aggregate median
gate is breached and >=80% of paired blocks breach it. If neither aggregate nor
>20% of blocks breach it, label it not reproduced; intermediate cases are inconclusive.
These rules are descriptive and were fixed before repetitions, not significance tests.
Selected-query warmup context differs from full workload execution. Targeted results
do not replace or revise the original recommendation.

Independently generate/freeze the full workload at seed 123 for each SF. Compare the
same two layouts across eight paired rounds, one full warmup and one measurement per
fresh reader. Apply the original gain/regression/amortization gates and original
construction costs. Do not re-vote/select another layout using held-out results.
Keep all parent evidence immutable and emit separate validation artifacts, including
failed attempts. One held-out seed improves evidence but does not establish transfer
to all parameters, scales or machines; independent answer validation remains pending.
