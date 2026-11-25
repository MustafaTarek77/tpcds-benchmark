# Analysis summaries

Track small CSV/JSON aggregates derived from saved raw records here. Document input
run IDs, aggregation commands, and exclusions. Include failures and timeout counts
alongside latency statistics.

`smoke-sf1-20261124.json` records the first three-query SF1 run, its source result
path and SHA-256, settings, independently read table counts, timings, and limitations.
The accompanying CSV selects native `queries` records with
`run_type == "measurement"`, copying query ID, iteration, status, `ms`, and row count.
Warmup records are excluded from measured timings and counted separately.

These single samples demonstrate execution, not stable latency estimates or a
scaling study. Raw data remains local; rerunning the commands in `baseline/README.md`
produces a new run with different timings.

`coverage-sf1-20261124-templates.csv` contains one row for each of the 99 query IDs.
`coverage-sf1-20261124.csv` contains 103 rows, splitting IDs 14, 23, 24, and 39 into
their a/b parts. The JSON summary records outcomes, settings, raw-result checksum,
and limitations. All parts passed in warmup and measurement; reference-answer
checks were skipped for stream-seeded parameters. Regenerate these files with
`scripts/summarize_coverage.py`; see `scripts/README.md`.

`runner-review-20261124.json` summarizes verification of the recovery extension:
11 passing integration tests, an SF1 run with 206 successful attempts, and a
separate controlled timeout fixture retaining both the timeout and successful retry.
This is software verification evidence, separate from the native BenchBox results.
