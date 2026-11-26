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

`advisor-votes-sf1-20261125.json` and its `-columns.csv` companion record the
first dynamic candidate-voting analysis for `store_sales`. They include the score
policy, input/evidence fingerprints, parser identity, diagnostics counts and six
proposed layouts. These are analysis outputs, not latency results or a measured
layout recommendation. Full per-query evidence stays under the ignored raw path
identified by the JSON summary.

`advisor-build-sf1-20261125.json` records construction/validation of the copied
original, date-key and date/item-key candidates. Each preserves the logical schema
and exactly matches all 2,880,404 target rows including duplicates and NULLs. It
records input/output hashes, construction timings, observed file sizes, 36 passing
tests and limitations. These durations describe construction, not benchmark-query
performance. File allocation history remains in copied/rebuilt files; compact
storage efficiency and a measured winning layout have not been established.

`advisor-comparison-pilots-20261125.json` records repeated workload comparisons at
SF1 and exploratory SF2, including all six layout summaries, guardrail decisions,
input/code fingerprints, observed round ranges and SF2 dataset counts. The two
`advisor-comparison-sf{1,2}-20261125-queries.csv` files retain per-query medians and
regression flags. All 14,832 executions succeeded. Date/item had the lowest median
workload time but exceeded the per-query regression gate at both scales; original
was retained. Timings vary substantially, so the pilot is not statistical proof.
This is separate from candidate-vote reports, which remain unmeasured proposals.

`final-evaluation-20261126.json` is the audited final four-scale result: SF2/SF4/
SF10/SF20, 6,592 successful executions, unchanged policy decisions, table counts,
phase durations, query-value checks, independent input aggregates and fingerprints.
Date/item is recommended at SF20; original is retained at the other factors.
SF10 Q65 uses a distinct deterministic-variant validation pass rather than a raw
output match. Some SF20 dimension/inventory populations are smaller than SF10;
the [report content](../../report/report-content.md) records that scaling caveat.

`followup-evaluation-20261126.json` preserves audited targeted/held-out evidence
before obsolete pilot database cleanup. Its distinct kernels are recorded, and
historical timings are not pooled into the final current-kernel experiment.
