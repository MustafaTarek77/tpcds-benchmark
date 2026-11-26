# Decision log

| Decision | Status | Reason / follow-up |
| --- | --- | --- |
| DuckDB as initial engine | Accepted | Preferred in `PLAN.md`; revisit if baseline feasibility exposes a blocker. |
| Python virtual environment | Implemented | Keep dependencies local to the project. |
| DuckDB 2.0.0 pin | Verified | SF1 baseline coverage and final four-scale execution completed on the pinned engine. |
| Local scripts and database files | Accepted design | Keep the initial workflow small and reproducible. |
| Separate baseline, experiment configs, raw results, and analysis | Accepted design | Keep provenance and evidence traceable. |
| Raw runs and datasets excluded from Git | Implemented ignore rules | Retain locally; version small summaries and report inputs. |
| Upstream repository and commit | Full SF1 execution coverage 2026-11-24 | BenchBox v0.5.1 at `91d357a1a2e4a6f327e7f14717c98470e3aa2f79`; all 99 query IDs passed, expanding to 103 parts per pass. Independent answer validation remains pending. |
| Baseline generation path | Accepted | Use BenchBox's bundled TPC-DS tools for reproduction; keep DuckDB extension experiments distinct. |
| pandas 3.1.1 setup workaround | Verified 2026-11-24 | Unmodified BenchBox preview imports TPCDI even for TPC-DS; pandas permits query preview. No TPC-DI experiments are added. |
| Smoke-test environment snapshot | Captured 2026-11-24 | `requirements-lock.txt` records installed versions and source pin for Python 3.12 / Ubuntu x86-64; package hashes and cross-platform verification remain outside this snapshot. |
| Initial smoke-test settings | Executed 2026-11-24 | SF1, three query IDs, seed 42, one warmup and one measurement, 4 DuckDB threads, 4 GB memory; not the final experiment protocol. |
| Full-coverage settings | Executed 2026-11-24 | Same SF1 data and DuckDB settings, isolated copied database, no query subset, one warmup and one measurement; whole-run timeout 900 seconds, no enforced per-query timeout. |
| Contribution scope | Implemented locally for review | Fault-tolerant execution layer: frozen SQL, enforced per-query deadlines, durable attempt journal, resume/retry, and explicit performance eligibility. See `scripts/README.md`. |
| Recovery storage | Implemented | Append-only checksummed journal is authoritative; state/CSV/report are derived and atomically replaced. Partial final fragments are archived; committed corruption is rejected. |
| Recovery execution | Implemented, Linux first | One persistent read-only DuckDB worker per segment, replaced after timeout/error/crash; parent-death cleanup also handles coordinator SIGKILL. |
| Retry and latency policy | Implemented | Keep all attempts; retries may explicitly change deadlines. Interrupted/restarted/retried runs cannot qualify as uninterrupted performance trials. |
| Repeated-query parameter policy | Implemented | New runner freezes exact SQL across repetitions. This differs from upstream stream-dependent seeds and must be disclosed in comparisons. |
| Advisor candidate voting | Implemented for review | Dynamic scope-aware votes from frozen SQL and read-only schema; one target table per invocation. Static BenchBox profiles are credited separately. |
| Advisor score policy | Initial heuristic | Strongest role per query part: direct filter 4, filtered inner join 3, join 1, group/order 0.5; multiplied by explicit query weight. Not a performance prediction. |
| Candidate budget and baseline | Implemented | Original plus top three single keys and at most two ordered pairs by default; positive co-occurrence required for pairs. Voting alone is unmeasured; recommendations are stored in comparison results. |
| Physical candidate construction | Implemented | SHA256-verified database copy, one-table ordered delete/insert retaining schema, one thread, ASC NULLS LAST, ANALYZE/checkpoint; copied original remains the control. Targets with indexes/defaults or unsupported constraints and databases with foreign keys are rejected for rewrites. |
| Candidate data validation | Implemented | Compare logical catalog, all table row counts and exact bidirectional EXCEPT ALL on the target, including duplicates/NULLs; source fingerprint unchanged. Separate final stages compare query values and timings. |
| Candidate storage accounting | Initial limitation | File copy plus transactional rewrite retains allocator history. Record file bytes and copy/rewrite/validation durations; do not equate these bytes with compact storage needs. |
| Layout measurement protocol | Implemented pilot | All candidates and copied control receive ANALYZE on every table; six rounds, rotated candidate order, one warmup plus one measured pass per fresh worker, same frozen SQL and 4 threads/4GB defaults. No OS cache flush. |
| Recommendation guardrails | Implemented pilot | Median weighted round total; >=5% gain, no query regression over both 25% and 2ms, incremental preprocessing amortized over declared expected runs (default 100). Incomplete comparisons have no recommendation. Thresholds are heuristics, not statistical proof. |
| SF1/SF2 pilot outcome | Verified 2026-11-25 | Six layouts × six rounds × warmup/measurement × 103 parts at each scale, all 14,832 executions successful. Date/item order had lowest median workload totals (~20%/~14% lower) but failed per-query regression gates; original retained. SF2 is exploratory/nonstandard; final course scales remain unselected. |
| Reference and final scales | Measured 2026-11-26 | SF10/SF20 passed bounded preparation/query probes. SF40 was cancelled at user request, not proven infeasible. Final factors 2,4,10,20 are 0.1/0.2/0.5/1.0 of the largest completed tested reference SF20. |
| Final measurement protocol | Completed | Fixed original/date-item pair, seed42, four paired rounds, one full warmup/measurement per reader, 4 threads/4GB and 30s deadlines; 6,592 successful statements. |
| Final recommendation | Measured | Aggregate reductions 11.0/16.1/17.6/26.2%; original at SF2/4/10 due to per-query regressions, date/item at SF20 under unchanged gates/cost model. |
| Final value/input checks | Completed | 411 direct output-value passes, one deterministic validation-only variant at SF10 Q65, and exact independent generated-input count/quantity/money checks at all four scales. No official answer oracle claim. |
| Non-monotonic generated populations | Reporting limitation | SF20 inventory/dimensions can be smaller than SF10 despite growing sales facts; native exports match actual counts. Cause not established. Do not attribute all cross-scale behavior only to increased volume or claim general scale transfer. |
| Report/template | Finalized | Three-page Letter PDF: two engineering pages plus evidence appendix. Mustafa Tarek is the sole author. Liberation Serif substitutes for unavailable Times New Roman and is recorded explicitly. No commit hashes appear in report text. |
| Submission verification | Passed | Source/evidence ZIP checksums verified; 62 tests pass from extracted source, archived run status works without warehouse databases, and PDF text can be rebuilt from the packaged Markdown/summaries. |
