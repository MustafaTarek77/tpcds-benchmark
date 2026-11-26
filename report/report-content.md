# TPC-DS on DuckDB: recoverable benchmarking and a workload-driven physical-layout advisor

**Report content draft — 26 November 2026.** This file collects the report narrative, methods, measured results, caveats, tables and references. PDF layout, fonts, cover and pagination are deliberately deferred until the user supplies the template. No new benchmark runs are required to format this content.

**Project:** INFO-H419 Data Warehouses, Part I (TPC-DS only). **Author currently recorded in PLAN.md:** Mohamed Samir. **Repository:** https://github.com/MustafaTarek77/tpcds-benchmark. **Scope:** educational partial reproduction; no official TPC-DS qualification or certified metric is claimed.

## Abstract

This project reproduces a local decision-support workload using pinned BenchBox tooling and DuckDB, and extends it with two components: a recoverable query runner and an explainable workload-driven physical-layout advisor. The runner freezes SQL and input fingerprints, enforces process-level deadlines, journals every attempt, and distinguishes interrupted/retried coverage from uninterrupted performance trials. The advisor analyzes the actual workload, proposes a bounded set of sort orders, constructs isolated layouts with equivalent data, and measures them under latency, regression and preprocessing-cost constraints.

The final experiment compares the original layout with a store_sales copy ordered by sold date and item at SF2, SF4, SF10 and SF20. Four paired rounds per scale produce 6,592 successful executions. The sorted layout reduces median workload time by 11.0%, 16.1%, 17.6% and 26.2%, respectively. Per-query regression checks retain the original at the first three scales; the SF20 candidate passes the declared policy. Actual output values, exact table-bag checks and independently parsed fact-data aggregates support correctness within the stated scope. SF10 Q65 needs a separately identified deterministic validation variant for an output difference. Timing variability, nonstandard-scale cardinality behavior and substantial validation/build costs limit broader conclusions.

## 1. Problem, objectives and boundaries

The assignment requires an upstream-based TPC-DS reproduction, a documented contribution relative to that baseline, investigation of a feasible local reference scale, measurements at approximately 0.1, 0.2, 0.5 and 1.0 times that reference, and delivery of a PDF report with a reproducible source ZIP. TPC-DI is outside scope. The transcribed requirements are in [docs/requirements.md](../docs/requirements.md) and [PLAN.md](../PLAN.md).

The research questions are: (1) can a local runner preserve complete, reviewable query history across failures without misleading performance comparisons; (2) can the selected workload produce inspectable physical-layout candidates; (3) does a fixed candidate improve measured workload latency across data scales; and (4) does any gain remain acceptable after individual-query regressions and preprocessing costs are considered? The advisor is allowed to retain the original layout.

DuckDB was selected as an embedded OLAP engine to keep setup local. The implementation targets Linux and one selected physical table. It does not implement a multi-table global optimizer, maintenance workload, production refresh strategy, or an official TPC performance metric.

## 2. Benchmark background and upstream selection

TPC-DS models a retail decision-support warehouse. Scale factor changes generated table populations rather than adding dimensions or query templates. Actual table counts and file bytes must be measured rather than inferred from the SF label. The official Version 4.0.0 published scale points begin at SF1000; the much smaller scales in this coursework are exploratory even when supported by the tools. The specification also prescribes execution and qualification procedures beyond the single-user rounds used here [1].

All 99 template IDs are selected. IDs 14, 23, 24 and 39 expand into a/b parts, giving 103 SQL parts per workload pass. BenchBox generates the SQL and parameter bindings; DuckDB executes them. The SQL is frozen once per source workload and reused unchanged across its warmups, measurements and any explicit retries.

| Item | Selected baseline |
| --- | --- |
| Repository | BenchBox-dev/benchbox |
| Release | v0.5.1 |
| Commit | 91d357a1a2e4a6f327e7f14717c98470e3aa2f79 |
| Python license | MIT; bundled TPC tooling has separate notices |
| Generator/query tools | BenchBox-bundled dsdgen/dsqgen 4.0.0 with upstream patches |
| Engine | DuckDB 2.0.0 |
| Python | 3.12.3 |
| Parser | SQLGlot fork bundled with the pinned BenchBox installation |

The audit also examined GEizaguirre/duckdb-tpc at commit 05e60cce47d4f0b25b4e8618e95a12e022ef17e9. That snapshot provided small scripts with a hard-coded SF1 path and no recognized license file found in the audit. BenchBox was selected for its reusable generation, DuckDB adapter, scale controls, structured outcomes and explicit licensing. The full snapshot-specific comparison is in [docs/baseline-assessment.md](../docs/baseline-assessment.md); these observations are not claims about later versions of either project.

BenchBox already provides result exports, warmups/repetitions, profiling/tuning facilities, static workload tuning profiles and sort-related DDL. DuckDB supplies SQL execution and automatic zonemaps. SQL parsing and sorting themselves are not claimed as new database algorithms. The project contribution is the dynamic, auditable decision pipeline and the explicit recovery/performance-history semantics built around these components [2,3].

| Capability | Existing upstream/engine role | Project extension |
| --- | --- | --- |
| Data and SQL generation | BenchBox bundled tools and templates | Immutable selected SQL and dataset/runtime fingerprints |
| Execution and records | DuckDB execution; BenchBox native results | Per-attempt durable journal, process deadlines, resume/retry and uninterrupted-performance eligibility |
| Layout proposals | BenchBox static profiles; vendored SQL parser | Scope-aware votes derived from the actual frozen workload and weights |
| Layout construction | Engine SQL and upstream sorting facilities | Isolated schema-preserving copies, exact validation and recorded construction costs |
| Selection | Existing engine metrics and tuning primitives | Paired experiments, regression/cost gates, fixed-candidate held-out checks and an explainable recommendation |

Related work such as DSB motivates evaluating workload-driven systems with parameter diversity and explicit tuning-resource costs [4]. This project does not use DSB generation or templates, implement a learned optimizer, or claim comparable research scope.

## 3. Architecture and artifact flow

```mermaid
flowchart TD
    U["Pinned BenchBox: data and query generation"] --> D["Persistent DuckDB warehouse"]
    U --> F["Frozen selected SQL and manifest"]
    D --> A["Read-only workload analysis"]
    F --> A
    A --> V["Dynamic votes and bounded candidates"]
    V --> B["Isolated layout copies and exact data checks"]
    B --> N["Equal statistics policy on measurement copies"]
    F --> R["Recoverable runner"]
    N --> R
    R --> J["Attempt journals, timings and outcomes"]
    J --> E["Paired comparison and policy gates"]
    E --> S["Audited summaries and report content"]
```

| Component | Main source | Responsibility |
| --- | --- | --- |
| Runner CLI | scripts/run_benchmark.py | Freeze/select SQL; run, resume, retry and inspect |
| Durability | scripts/recoverable/storage.py | Checksummed append-only events; lock and atomic derived outputs |
| Worker/coordinator | scripts/recoverable/worker.py and runner.py | Read-only execution, process lifecycle, deadlines and eligibility |
| Voting | scripts/advisor/voting.py | Conservative lineage signals, deduplication and ranking |
| Construction | scripts/advisor/building.py | Copy, ordered rewrite, schema/count/bag checks |
| Evaluation/follow-up | scripts/advisor/evaluation.py and followup.py | Controlled trials, regression checks and held-out parameters |
| Final orchestration | scripts/final_experiments.py | Capacity probes, four scales and independent input checks |
| Validation/audit | scripts/validate_results.py and collect_evidence.py | Actual value comparison and evidence integrity |
| Storage management | scripts/manage_storage.py | Preserve audited history before removing obsolete data/copies |

Generated warehouse data and database files are local and excluded from Git. Small summaries and experiment protocols are versioned. Each run stores manifest.json, frozen workload SQL, attempts.jsonl, attempts.csv and derived reports. Database files are separate from these logs: preserving query attempts does not create another full warehouse per retry.

## 4. Recoverable execution design

A run is a prepared experiment containing a database identity, frozen SQL parts, settings, repetitions and runtime/code identity. A query slot is a phase/trial/query-ID combination. An attempt is one execution of that slot; retrying creates another attempt rather than replacing the original. Warmups execute the same frozen SQL but are excluded from measured latency totals.

The coordinator records a durable start before dispatch, then an outcome after execution and complete batched retrieval. One persistent read-only DuckDB worker is used per segment. A coordinator deadline can terminate a busy worker; a new worker is created after timeout/error/crash. Startup has a separate deadline. Linux parent-death cleanup prevents an orphaned busy worker after coordinator SIGKILL. Reader connections are not allowed to mutate the warehouse.

The append-only JSONL journal has sequence numbers, previous-record hashes and checksums, and is protected by a single-writer lock. State JSON, CSV and reports are derived and atomically replaced. Incomplete final fragments are archived before repair; corruption in committed records is rejected. Signals are handled at coordinator checkpoints so an interruption does not split an in-memory/durable commit.

| Outcome/action | Meaning |
| --- | --- |
| SUCCESS | Query executed and result retrieval completed |
| ERROR | SQL or execution error retained with its reason |
| TIMEOUT | Deadline exceeded; no fabricated completed latency |
| WORKER_CRASH | Worker communication/process failure retained |
| INTERRUPTED | Attempt did not finish durably before interruption |
| resume | Select unfinished slots, preserving completed successes |
| retry | Explicitly select failed slots; append new attempts without deleting earlier outcomes |

Only a fresh, completed performance run with successful slots, one original invocation, one worker segment and no failed attempts qualifies structurally as uninterrupted. A retry can recover coverage but cannot repair a performance trial. SQL/database/runtime changes require a new run. Structural eligibility does not establish answer correctness or controlled OS cache state. Query elapsed_ms includes execute and fetch-to-completion but excludes startup, IPC and journal/report I/O.

This frozen-parameter policy differs from native BenchBox stream-dependent parameterization. Historical native timings are consequently not treated as paired before/after measurements of identical SQL.

## 5. Workload-derived layout advisor

The advisor reads the frozen workload and physical catalog. It resolves table aliases and supported simple CTE/derived projections. It records unsupported or ambiguous cases instead of inventing lineage. Each invocation targets one table, but analysis includes selected queries and neighboring-table filters in the workload; an inner dimension filter can therefore support a fact-table join key.

| Signal | Weight | Interpretation |
| --- | --- | --- |
| Direct supported literal filter | 4 | Target-column equality/range/literal IN/IS NULL |
| Filtered inner equijoin | 3 | Target key joins an alias with a supported local filter |
| Plain equijoin | 1 | Weak locality candidate |
| Grouping or ordering column | 0.5 | Weak signal, not assumed to cause speedup |

For query part q, column c and declared query weight w_q, the contribution is w_q multiplied by the maximum applicable role weight for that column in that part. The column score is the sum of these contributions across parts. Repeated predicates, multiple aliases and overlapping roles do not multiply the vote within a part. Warmups, trials and retries do not create additional votes. Final workload weights are all one.

The bounded initial shortlist retains the unchanged original, three top single-column orders and at most two ordered pairs from positively co-occurring keys. Both prefix orders are considered within the pair budget. Pair scores are proposal heuristics, not performance estimates. The initial SF1 top columns were ss_sold_date_sk (146), ss_store_sk (61) and ss_item_sk (55). The six-layout pilot qualified all 103 parts, found target signals in 67, and recorded analysis limits in 95; qualification is not complete SQL semantic analysis.

The six candidates were original; sold date; store; item; sold date then item; and item then sold date. The date/item pair was fixed from those pilots before final larger-scale and held-out testing. Final evaluation compares only that fixed pair against original, without selecting another layout after inspecting final measurements.

A candidate is built in a verified whole-database copy. The target is sorted through a temporary table and transactionally deleted/reinserted with ASC NULLS LAST, one construction thread and insertion-order preservation. Its definition and dependent views remain intact; no extra ART index is created. ANALYZE and checkpoint follow. Separate measurement copies apply ANALYZE to every physical table for both layouts. The initial builder rejects targets with unsupported constraints/indexes/defaults and databases with foreign keys rather than silently dropping them.

Catalog definitions and all table counts are checked, and bidirectional EXCEPT ALL verifies exact target-table values, NULLs and duplicate multiplicities. The original dataset fingerprint is rechecked. This exhaustive check is expensive: at SF20 the original and candidate target-bag checks took approximately 606 and 767 seconds, respectively; the candidate rewrite took approximately 288 seconds. These construction/validation costs are separate from query latency.

## 6. Experimental environment and protocol

| Setting | Recorded value |
| --- | --- |
| CPU | 11th Gen Intel(R) Core(TM) i7-11800H @ 2.30GHz |
| Logical CPUs | 16 |
| Total RAM | 32065876 kB (approximately 30.6 GiB) |
| Final platform | Linux-7.0.0-44-generic-x86_64-with-glibc2.39 |
| DuckDB / Python | 2.0.0 / 3.12.3 |
| Query resources | 4 threads; DuckDB memory_limit=4GB |
| Construction | 1 thread; ASC NULLS LAST; preserved insertion order |
| Query deadline | 30 seconds; separate 15-second worker startup deadline |
| Final workload | All 99 template IDs / 103 parts; seed 42; all weights 1 |
| Final repetitions | 4 paired rounds; 1 full warmup + 1 measured pass per fresh reader |
| Cache policy | No OS cache flush; same full-workload warmup protocol |
| Layout order | Seeded alternating pair order; each layout occupies each position twice |
| Query order | Fixed frozen order across layouts and rounds |

The host was a general workstation rather than a fully isolated benchmark appliance. A 4 GB DuckDB setting does not bound total process RSS, and the machine has more RAM than that setting. OS caches, background activity, engine parallelism and memory pressure can affect timings. The final comparisons use kernel 7.0.0-44; old-kernel pilot results remain separate.

For each round, workload time is the sum of measured query-part latencies times their workload weights. The primary reported statistic is the median of four round totals, rather than a sum of independently chosen per-query medians. The minimum and maximum round totals describe observed variation; they are not confidence intervals. Each scale executes 2 layouts × 4 rounds × 2 passes × 103 parts = 1,648 statements, giving 6,592 across four scales: 3,296 warmup and 3,296 measurement executions. Only measured passes contribute to the reported latency totals; each scale has four paired blocks, not thousands of independent repetitions per query. Failures and timeouts are never silently dropped or substituted with completed latencies.

## 7. Capacity selection and scale limitations

Generation and loading were timed as separate native commands on fresh data paths. Each combined preparation received a 600-second budget, with a 25 GiB database limit and a 100 GiB free-disk reserve. Successfully loaded probes also executed representative templates 4,14,23,64,95 under the query deadline. SF10 and SF20 completed these probes. SF40 generation was cancelled at the user’s request to bound the search and finish the project; it was not demonstrated to be infeasible.

| Probe SF | Generation command (s) | Load command (s) | Outcome |
| --- | --- | --- | --- |
| 10 | 197.19 | 55.86 | Feasible: representative queries passed |
| 20 | 492.64 | 63.48 | Feasible: representative queries passed |
| 40 | 332.61 | Not reached | Cancelled; feasibility unknown |

SF20 is therefore the largest completed tested feasible reference under these practical limits, not an absolute hardware maximum. Final factors 2,4,10,20 are exactly 0.1,0.2,0.5,1.0 times that reference. The total workflow also requires copying, sorting, validation and repeated querying; these costs are not covered by the 600-second generation/load budget.

| SF | Fraction | Total rows incl. metadata | store_sales rows | Source file (GiB) | Generation (s) | Load (s) |
| --- | --- | --- | --- | --- | --- | --- |
| 2 | 0.1 | 30,395,508 | 5,760,749 | 0.538 | 49.98 | 13.08 |
| 4 | 0.2 | 60,686,221 | 11,519,024 | 1.073 | 95.20 | 20.95 |
| 10 | 0.5 | 191,496,659 | 28,800,991 | 2.903 | 197.19 | 55.86 |
| 20 | 1.0 | 131,673,402 | 57,598,932 | 5.116 | 492.64 | 63.48 |

**Important scaling caveat:** observed table populations are not monotonic in the nominal SF labels. SF20 has fewer inventory, item and some other dimension rows than SF10, although the sales fact tables grow. Actual counts match the native load exports. This draft does not establish the cause or certify that this nonstandard-scale behavior is intended by the generator. Generator behavior must be audited before stronger claims about scale generalization. Treat the four populations as the measured datasets; do not claim that every table doubled from SF10 to SF20.

| Table | SF2 | SF4 | SF10 | SF20 |
| --- | --- | --- | --- | --- |
| store_sales | 5,760,749 | 11,519,024 | 28,800,991 | 57,598,932 |
| catalog_sales | 2,880,058 | 5,759,989 | 14,401,261 | 28,803,583 |
| web_sales | 1,439,247 | 2,879,360 | 7,197,566 | 14,396,103 |
| inventory | 16,966,305 | 36,019,566 | 133,110,000 | 18,271,305 |
| item | 26,000 | 46,000 | 102,000 | 28,000 |
| customer | 144,000 | 233,000 | 500,000 | 266,000 |
| store | 22 | 42 | 102 | 44 |
| warehouse | 5 | 6 | 10 | 5 |

This confounds a simple cross-scale “only data volume changed” interpretation. More rows in a wide sales fact table can increase file size even when total row count falls because a narrow inventory table shrinks. Layout gains remain within-dataset comparisons of equivalent inputs; the SF20 result alone does not prove transfer to a generally larger warehouse with monotonically growing dimensions.

## 8. Recommendation rules and cost model

Let W_original and W_candidate be median weighted round totals, and let C_incremental be max(0, candidate preprocessing seconds minus copied-original preprocessing seconds). The rules were fixed before final evaluation and retained through follow-ups:

1. At least 5% lower median workload runtime.
2. No positive-weight query whose median slowdown exceeds both 25% of its original median and 2 ms. Equivalently, candidate_median − original_median must not exceed max(0.25 × original_median, 2 ms).
3. Incremental preprocessing must amortize within 100 expected workload repetitions.
4. All compared runs must be complete, successful, uninterrupted and cover the same selected SQL; row-count inconsistency or invalid timing prevents a recommendation.

Eligible layouts are ranked by W + C_incremental / 100, with units converted consistently. Break-even repetitions are the ceiling of incremental preprocessing cost divided by per-workload runtime saving. Preprocessing includes construction, exact validation, measurement copying and statistics refresh. It is an experimental incremental cost relative to a copied control, not a universal deployment-cost estimate. Expected repetition count and workload weights are assumptions; another workload frequency can change the decision without changing the measured latencies. Observed database file bytes are reported but not optimized as compact storage because copy/delete/insert retains allocator history.

## 9. Final measured results

| SF | Original median (s) | Original min–max (s) | Sorted median (s) | Sorted min–max (s) | Runtime reduction | Recommendation |
| --- | --- | --- | --- | --- | --- | --- |
| 2 | 5.221 | 4.899–5.482 | 4.646 | 4.590–4.677 | 11.0% | Original |
| 4 | 9.112 | 8.618–9.440 | 7.643 | 7.459–7.743 | 16.1% | Original |
| 10 | 20.266 | 20.024–20.496 | 16.690 | 16.435–16.801 | 17.6% | Original |
| 20 | 31.292 | 30.877–31.873 | 23.087 | 22.693–23.436 | 26.2% | Date + item |

The sorted layout has lower median aggregate runtime in all four measured datasets. It is recommended only at SF20 because the other scales exceed the per-query regression gate. At SF20, runtime falls from 31.292 s to 23.087 s (26.2%) and no measured query exceeds that gate. This is a conditional policy outcome for these inputs, settings and repetitions, not statistical proof or a guarantee for other datasets.

| SF | Queries above regression gate | Decision reason |
| --- | --- | --- |
| 2 | 6, 30, 37, 45, 54, 62 | Per-query regression guardrail exceeded |
| 4 | 6, 15, 20, 21, 32, 62, 82, 83, 90, 94 | Per-query regression guardrail exceeded |
| 10 | 20, 30, 32, 40, 41, 81, 90 | Per-query regression guardrail exceeded |
| 20 | None | All gates passed |

| SF | Incremental preprocessing (s) | Break-even workloads | Amortized candidate time at 100 repeats (s) |
| --- | --- | --- | --- |
| 2 | 7.25 | 13 | 4.718 |
| 4 | 23.73 | 17 | 7.881 |
| 10 | 331.96 | 93 | 20.010 |
| 20 | 490.54 | 60 | 27.992 |

The 26.2% SF20 figure excludes preprocessing. Under the declared 100-repeat model, its amortized candidate cost is about 27.992 s per workload versus 31.292 s for the original; the approximately 490.54-second incremental preparation cost breaks even after 60 workload repetitions. Thus deployment frequency matters even where query execution is faster.

| SF | Loaded source (GiB) | Sorted measurement artifact (GiB) |
| --- | --- | --- |
| 2 | 0.538 | 0.803 |
| 4 | 1.073 | 1.603 |
| 10 | 2.903 | 4.129 |
| 20 | 5.116 | 7.621 |

These are observed allocated file sizes. The rebuilt file may be larger because old blocks/allocation history remain; this experiment does not establish compact-storage benefits or a final size-optimal design.

## 10. Correctness checks and evidence audit

Validation is separate from timed execution and uses several layers: (a) whole-database copy fingerprints; (b) preserved logical definitions and all table counts; (c) exact target-table bag equality, including NULLs and duplicates; (d) retrieved query-result value comparisons between layouts; and (e) independent Python parsing of generated fact data. These checks are complementary, and none alone establishes official benchmark qualification.

| SF | Raw query-value passes | Deterministic-variant passes | Independent input check |
| --- | --- | --- | --- |
| 2 | 103 | 0 | Count / quantity / net-paid cents match |
| 4 | 103 | 0 | Count / quantity / net-paid cents match |
| 10 | 102 | 1 | Count / quantity / net-paid cents match |
| 20 | 103 | 0 | Count / quantity / net-paid cents match |

Across the final four scales, 411 of 412 scale/query-part comparisons pass direct unordered value comparison and one passes a separately recorded deterministic variant. Non-floating values, column names/types, NULLs and multiplicities are exact; floating values use relative tolerance 1e-6 and absolute tolerance 1e-8 with one-to-one matching. At SF10 Q65, raw output bags differed. Appending all output ordinals to the root ORDER BY in a validation-only LIMIT variant resolved the difference. This status is distinguished from a direct pass; the original benchmark SQL and its timings were not changed. This is not reported as an exact match of the original raw Q65 outputs.

| SF | Independent row count | Independent quantity sum | Independent net-paid cents | Matches DuckDB |
| --- | --- | --- | --- | --- |
| 2 | 5,760,749 | 277,919,378 | 948,085,172,669 | True |
| 4 | 11,519,024 | 555,647,683 | 1,894,248,396,598 | True |
| 10 | 28,800,991 | 1,389,189,289 | 4,736,409,590,284 | True |
| 20 | 57,598,932 | 2,778,117,714 | 9,470,969,177,103 | True |

The independent check decompresses every generated store_sales record and computes counts and sums with integer arithmetic, including exact money cents. It accepts the native non-terminated pipe format and terminated records. Matching these aggregates checks loading and two measures independently of DuckDB’s aggregation implementation, but it is not a complete independent oracle for all 99 queries. Full official qualification-parameter answers were not validated.

The final audit verified journal chains, SQL bytes, database fingerprints, settings, archived code and recomputed recommendation decisions. Obsolete pilot databases/data were removed only after freezing an audited historical summary; compact metadata, SQL, journals and value evidence were retained. Final source/measurement data remains separate from the versioned small summaries.

The completed local software suite contains 62 passing tests. Coverage includes actual DuckDB execution, warmup/measurement separation, deadlines and worker death, SIGINT/SIGTERM/SIGKILL recovery, writer locking, torn/corrupt journal handling, changed-input guards, scoped SQL-voting cases, data-preserving rewrites, recommendation gates, held-out inputs, value/duplicate/NULL matching and decimal precision. Passing tests support the implementation behavior; they are not a performance confidence interval or official answer qualification.

## 11. Pilots, regression confirmation and held-out parameters

The earlier six-layout SF1/SF2 pilots executed 14,832 statements successfully. Date/item sorting had the lowest median aggregate runtime (about 20% and 14% lower), but per-query gates retained original at both. Those pilot timings are historical context rather than the final four-scale measurements.

Targeted diagnostics then compared the fixed original/date-item pair in 20 balanced paired blocks, with one selected-query warmup and three measurements per reader. The three measurements were reduced to a block median, avoiding treating within-reader repeats as independent blocks. The same 25%/2 ms gate was used. A slowdown was labelled reproduced only if the aggregate gate and at least 80% of blocks breached it; not reproduced required no aggregate breach and at most 20% of blocks breaching it. Intermediate results would be inconclusive. These are descriptive labels, not statistical tests.

| SF | Query | Original median (ms) | Sorted median (ms) | Blocks over gate | Diagnostic label |
| --- | --- | --- | --- | --- | --- |
| 1 | 19 | 17.458 | 12.928 | 0/20 | not_reproduced |
| 1 | 37 | 8.313 | 8.676 | 3/20 | not_reproduced |
| 2 | 19 | 21.627 | 13.362 | 0/20 | not_reproduced |
| 2 | 37 | 8.775 | 9.439 | 1/20 | not_reproduced |
| 2 | 90 | 11.308 | 11.534 | 0/20 | not_reproduced |
| 2 | 91 | 20.614 | 20.883 | 1/20 | not_reproduced |

Q37, Q90 and Q91 do not reference store_sales and had identical EXPLAIN plans across layouts. Q19 does use it and had a different plan. The old blockers did not reproduce under the selected-query protocol. This is consistent with timing variability, but does not prove noise: isolated warmup/cache context differs from the full workload, and preceding-query/cache interactions could affect an unrelated table’s query.

| SF | Held-out seed | Original (s) | Sorted (s) | Runtime reduction | Recommendation | Queries over gate |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 123 | 3.117 | 2.887 | 7.4% | Original | 25, 62, 99 |
| 2 | 123 | 8.374 | 7.329 | 12.5% | Date + item | None |

Seed 123 changed SQL for 90 of the 103 parts; the two layouts remained fixed. Eight paired full-workload rounds per scale used the original gates and recorded original construction costs. SF1’s held-out gain was about 7.4%, but Q25/Q62/Q99 blocked a recommendation. A fresh SF2 held-out comparison passed its gates with about 12.5% lower runtime. The originally interrupted SF2 run was excluded, not completed by appending performance retries. In total, targeted and held-out follow-ups executed 7,552 successful statements.

The OS kernel changed overnight from 7.0.0-43 to 7.0.0-44 while Python, DuckDB, BenchBox and runner code stayed pinned. The fresh SF2 follow-up explicitly acknowledges that platform-only change; all its trials use the new environment. Historical results from different kernels are not pooled. Historical context in the final summary was preserved from audited results before old database cleanup; it was not silently revalidated against deleted files.

## 12. Discussion and limitations

The final result supports a narrow conclusion: one workload-derived table order improved measured aggregate runtime across the four actual datasets, and passed the unchanged policy at SF20. It does not establish that the advisor always improves a warehouse. The original is a defensible recommendation at the other sizes, showing the effect of individual-query constraints and preprocessing assumptions.

- **Dataset-scale behavior:** SF20 has non-monotonic dimension/inventory cardinalities. Nominal SF alone does not isolate a monotonic data-volume effect; generator behavior needs further investigation before stronger scaling claims.
- **Timing uncertainty:** four final paired rounds, a general workstation and observed ranges do not establish significance. The 5% floor is a heuristic, and checking many queries can produce unstable vetoes.
- **Cache and resources:** no cold-cache study, fixed 4 GB engine setting and host background activity; total RSS is not directly bounded by that setting.
- **Candidate search:** one target table, fixed heuristic weights and conservative incomplete SQL lineage; no selectivity model, multi-table combinatorial search or global optimality proof.
- **Parameter coverage:** one final seed and one held-out seed; 13 parts remain unchanged under the held-out seed.
- **Validation scope:** same-engine output agreement, one distinct deterministic-variant pass, and three independent input aggregates; no complete official answer oracle.
- **Construction/cost:** exhaustive checking is disk-intensive; allocated files retain history; the amortization model depends on a copied control and 100 expected repetitions. Maintenance/refresh and compact storage are not studied.
- **Capacity:** SF20 is largest completed tested, not proven largest feasible. SF40 was cancelled to finish within the user’s time budget.
- **Portability:** Linux process-cleanup design, pinned Python/tool binaries and one machine; future environments may differ.

## 13. Reproduction, inspection and delivery

The detailed procedure is in [docs/reproduction.md](../docs/reproduction.md), with CLI reference in [scripts/README.md](../scripts/README.md). It requires Linux, Python 3.12, Git, local disk and internet access to install the pinned tools. No server database, cloud account, model API key or GPU is needed. The final scripts are local Python processes; they can run from the user’s terminal without an active assistant conversation.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt
.venv/bin/python -m unittest discover -s tests -v

# Fresh bounded reproduction; choose new directory names if these exist.
.venv/bin/python scripts/final_experiments.py capacity \
  --output-dir results/raw/reproduce-capacity --start 10 --max-probes 2 --budget 600
.venv/bin/python scripts/final_experiments.py run \
  --capacity results/raw/reproduce-capacity/capacity.json \
  --output-dir results/raw/reproduce-four-scales --rounds 4
.venv/bin/python scripts/collect_evidence.py \
  --experiment-dir results/raw/reproduce-four-scales \
  --capacity results/raw/reproduce-capacity/capacity.json \
  --output results/summaries/reproduced-evaluation.json
```

Fresh paths prevent cached files from being mistaken for newly timed generation. Exact files and latencies need not match historical bytes/timings. Resume/retry is appropriate for coverage, but an interrupted performance comparison requires fresh trials. The orchestration can reuse completed immutable comparisons after a later validation/reporting failure without relabelling an interrupted performance run.

The final PDF will use the user-supplied template. The final ZIP is deferred until that report is ready; it will contain source, requirements, tests, report/figures, summaries and compact evidence while excluding .git, .venv, credentials, generated warehouse data, DuckDB files and spill files. Optional requirements-report.txt pins rendering utilities, but no PDF font/layout choices are approved by this draft.

## 14. Conclusion

The project delivers an upstream-based warehouse benchmark with an explicit original delta: durable recoverable execution and an explainable, measured layout-advisor pipeline. It preserves failed attempts without treating retries as uninterrupted trials, derives candidates from frozen workload SQL, verifies isolated data-preserving layouts, and applies declared performance/cost constraints. The final date/item order reduces SF20 workload median from 31.292 s to 23.087 s and passes the policy for that actual dataset. At smaller factors, aggregate gains coexist with query-level regressions, so original is retained. The report must present these conditional outcomes alongside nonstandard-scale behavior, variability and validation limits rather than claim universal improvement or official TPC-DS compliance.

## 15. Planned figures for the template stage

| Figure | Content/data | Interpretation requirement |
| --- | --- | --- |
| Architecture | Diagram in section 3 | Distinguish upstream generation, engine execution and project extensions |
| Workload latency | Section 9 medians with observed min/max bars | Observed ranges, not confidence intervals; label each SF |
| Generation/loading | Section 7 separate phase-command times | Startup/cache verification included; SF40 cancelled, not failed |
| Database bytes | Section 9 source and rebuilt artifact sizes | Allocated artifact size, not compact storage benefit |
| Query effects | Per-query data in final-evaluation JSON | Show gains/regressions with the unchanged gate and query IDs |

## References

[1] Transaction Processing Performance Council. *TPC-DS Standard Specification*, Version 4.0.0, November 2024. Relevant clauses: 2/2.5 (schema and physical design), 3.1 (scaling), 4 (queries), 7.2/7.4 (execution), 7.5 (qualification), 7.6 (metrics). https://www.tpc.org/TPC_Documents_Current_Versions/pdf/TPC-DS_v4.0.0.pdf

[2] BenchBox Project. *BenchBox v0.5.1*, pinned commit 91d357a1a2e4a6f327e7f14717c98470e3aa2f79. https://github.com/BenchBox-dev/benchbox/tree/91d357a1a2e4a6f327e7f14717c98470e3aa2f79. Upstream notices are retained in [baseline/notices/](../baseline/notices/).

[3] DuckDB. *Indexing and zonemap performance documentation*, version 2.0. https://duckdb.org/docs/2.0/guides/performance/indexing

[4] Ding, B., Chaudhuri, S., Gehrke, J., and Narasayya, V. *DSB: A Decision Support Benchmark for Workload-Driven and Traditional Database Systems*. PVLDB 14(13), 3376–3388, 2021. DOI: 10.14778/3484224.3484234. https://vldb.org/pvldb/vol14/p3376-ding.pdf

## Appendix A. Full loaded table cardinalities

| Table | SF2 | SF4 | SF10 | SF20 |
| --- | --- | --- | --- | --- |
| call_center | 8 | 12 | 24 | 6 |
| catalog_page | 11,718 | 11,718 | 12,000 | 11,718 |
| catalog_returns | 288,491 | 576,254 | 1,439,749 | 2,882,133 |
| catalog_sales | 2,880,058 | 5,759,989 | 14,401,261 | 28,803,583 |
| customer | 144,000 | 233,000 | 500,000 | 266,000 |
| customer_address | 72,000 | 116,000 | 250,000 | 133,000 |
| customer_demographics | 1,920,800 | 1,920,800 | 1,920,800 | 1,920,800 |
| date_dim | 73,049 | 73,049 | 73,049 | 73,049 |
| dbgen_version | 1 | 1 | 1 | 1 |
| household_demographics | 7,200 | 7,200 | 7,200 | 7,200 |
| income_band | 20 | 20 | 20 | 20 |
| inventory | 16,966,305 | 36,019,566 | 133,110,000 | 18,271,305 |
| item | 26,000 | 46,000 | 102,000 | 28,000 |
| promotion | 322 | 366 | 500 | 355 |
| reason | 75 | 75 | 75 | 75 |
| ship_mode | 20 | 20 | 20 | 20 |
| store | 22 | 42 | 102 | 44 |
| store_returns | 575,285 | 1,149,565 | 2,875,432 | 5,755,095 |
| store_sales | 5,760,749 | 11,519,024 | 28,800,991 | 57,598,932 |
| time_dim | 86,400 | 86,400 | 86,400 | 86,400 |
| warehouse | 5 | 6 | 10 | 5 |
| web_page | 74 | 106 | 200 | 264 |
| web_returns | 143,629 | 287,614 | 719,217 | 1,439,266 |
| web_sales | 1,439,247 | 2,879,360 | 7,197,566 | 14,396,103 |
| web_site | 30 | 34 | 42 | 28 |

## Appendix B. Evidence map and draft status

| Artifact | Purpose |
| --- | --- |
| results/summaries/final-evaluation-20261126.json | Audited final measurements, data counts, decisions, validation and hashes |
| results/summaries/followup-evaluation-20261126.json | Preserved audited diagnostic/held-out context |
| results/summaries/advisor-comparison-pilots-20261125.json | Six-layout pilot results |
| experiments/final-protocol.json | Declared final settings, fixed candidate and scale-search scope |
| docs/reproduction.md | Setup and repeat/inspect procedures |
| results/raw/four-scales-20261126/ | Local detailed journals, frozen SQL, builds and value evidence; excluded from Git |
| results/raw/final-software-tests.log | Completed 62-test log; local |
| report/report-content.md | This editable content source; PDF formatting deferred |

**Current delivery status:** experiment execution, validation and content drafting are complete. PDF styling/rendering and final ZIP packaging remain pending the supplied template. This draft must be reviewed for author/title/template-specific requirements before final submission. No PDF has been generated as part of this content-writing step.
