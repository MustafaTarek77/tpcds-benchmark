# TPC-DS Benchmarking and Layout Selection with DuckDB

*Technical Report — INFO-H419, Data Warehouses, Part I*

**Author:** Mustafa Tarek

**Repository:** [https://github.com/MustafaTarek77/tpcds-benchmark](https://github.com/MustafaTarek77/tpcds-benchmark)

A local Python workflow evaluates whether ordering a TPC-DS fact table improves DuckDB query performance. BenchBox generates data and SQL; the project adds recoverable execution and an advisor that constructs equivalent layouts and compares their costs.

**Result:** all 6,592 executions across SF2, SF4, SF10 and SF20 succeeded. Date/item ordering reduced median workload time at every tested scale, but passed the complete recommendation policy only at SF20: 31.292 s fell to 23.087 s, a 26.2% reduction before preprocessing cost.

## 1. ARCHITECTURE AND DESIGN

BenchBox v0.5.1 supplies TPC-DS 4.0.0 generation tools, structured results and static tuning facilities [1]. DuckDB 2.0.0 supplies embedded analytical execution. The extensions are dynamic candidate selection, isolated validation, controlled comparisons and explicit recovery history.

```mermaid
flowchart LR
    G[BenchBox generation] --> D[DuckDB source]
    G --> Q[Frozen SQL]
    Q --> V[Workload votes]
    V --> L[Layout copies]
    D --> L
    Q --> R[Query runner]
    L --> R
    R --> E[Journal and measurements]
    E --> C[Cost and regression checks]
```

*Figure 1. Generation is reused from BenchBox; the runner, dynamic advisor and comparison policy form the project extension.*

**Candidate selection.** SQL analysis resolves supported aliases/projections against the catalog. Each query contributes its strongest signal per column: direct filter 4, filtered inner join 3, plain join 1, or grouping/ordering 0.5. References are deduplicated; unsupported lineage is reported. These heuristic scores rank experiments, not predicted latency.

The pilot shortlisted original, three single keys and two co-occurring ordered pairs. Date/item was fixed before final evaluation. Rebuilding only `store_sales` bounds search/copy costs while retaining the full multi-table workload.

**Physical layout.** A verified database copy receives rows in `ss_sold_date_sk, ss_item_sk` order (`ASC NULLS LAST`), retaining the schema and views. Ordered data may help automatic zonemaps [3]; no extra index is created. Catalog/count checks and bidirectional `EXCEPT ALL` verify preserved values, NULLs and duplicates. Both measurement copies receive `ANALYZE` on every table.

## 2. STATE, RECOVERY AND OBSERVABILITY

Preparation freezes SQL, settings and database/runtime fingerprints. Each warmup/measurement slot can have multiple attempts. The coordinator journals starts before dispatch and outcomes after full result retrieval. The append-only journal is authoritative; CSV/JSON reports are derived. Sequence numbers, checksums, atomic writes and a writer lock protect history.

A separate read-only worker allows the coordinator to terminate a query at its deadline. Resume selects unfinished slots; retry selects failures. Both preserve earlier attempts. Linux parent-death cleanup handles coordinator termination.

Performance eligibility requires successful slots, one original invocation and one worker segment. Interrupted trials need fresh runs. A later validation failure can reuse an already completed comparison. Timings cover execution and retrieval, excluding startup, IPC and durable logging. Logs identify phase, query, trial, attempt, outcome and duration.

## 3. EXECUTION AND RESULTS

The host used an Intel Core i7-11800H, 16 logical CPUs and approximately 30.6 GiB RAM. Final readers used four threads, a 4 GB DuckDB memory setting and 30-second query deadlines. Generation/loading probes completed at SF10 and SF20 within a combined 600-second preparation budget. SF40 was cancelled to bound project time; its feasibility remains unknown. SF20 is the largest completed tested reference, not a proven hardware maximum.

Final factors 2, 4, 10 and 20 are 0.1, 0.2, 0.5 and 1.0 times that reference. Each scale uses four paired rounds, alternating layout order. A fresh reader executes one full warmup and one measured pass with identical seed-42 SQL. The 99 templates expand to 103 parts, giving 1,648 executions per scale. Of the 6,592 total, 3,296 are warmups. OS caches are not flushed.

| SF | `store_sales` rows | Original median (s) | Date/item median (s) | Runtime reduction | Recommendation |
| --- | --- | --- | --- | --- | --- |
| 2 | 5.76 M | 5.221 | 4.646 | 11.0% | Original |
| 4 | 11.52 M | 9.112 | 7.643 | 16.1% | Original |
| 10 | 28.80 M | 20.266 | 16.690 | 17.6% | Original |
| 20 | 57.60 M | 31.292 | 23.087 | 26.2% | Date + item |

*Table 1. Medians of four measured workload totals. Each query-part weight is one. Gains compare layouts within the same dataset.*

**Selection policy.** A candidate needs at least 5% lower workload time, no query whose median slowdown exceeds both 25% and 2 ms, and recovery of incremental preprocessing cost within 100 workload repetitions. Eligible layouts are ranked by runtime plus amortized preparation cost. SF2/SF4/SF10 fail the per-query gate despite faster totals. SF20 passes all gates. Its approximately 490.54-second incremental preparation cost breaks even after 60 repetitions; at 100 repetitions, amortized candidate cost is 27.992 s per workload. This cost is relative to the copied control and is not a universal deployment estimate.

**Validation.** Direct output-value comparisons pass for 411 of 412 scale/query-part combinations. SF10 Q65 returns different raw output bags; a separately recorded validation-only variant with deterministic ordering resolves that difference. Benchmark SQL and timings remain unchanged. Comparisons preserve exact non-floating values, NULLs and multiplicities, with relative `1e-6` and absolute `1e-8` floating tolerances. Independent Python parsing of every generated `store_sales` record matches DuckDB's count, quantity sum and net-paid cents at all four scales. This provides layout/load evidence, not an official answer oracle.

All 62 tests pass, covering recovery, integrity, layout construction and comparison. Isolated 20-block checks did not reproduce earlier Q37/Q90/Q91 slowdowns. Seed-123 full-workload validation retained original at SF1 and selected date/item at SF2. Historical timings remain separate; final runs used kernel `7.0.0-44`.

## 4. TRADEOFFS, LIMITATIONS AND REPRODUCTION

**Scale behavior limits the conclusion.** Observed populations are not monotonic in nominal SF: `inventory` falls from 133.1 million rows at SF10 to 18.3 million at SF20, and `item` falls from 102,000 to 28,000, while sales facts grow. Actual counts match native exports, but the cause of this nonstandard-scale behavior is not established. The SF20 layout comparison uses equivalent inputs; the cross-scale timings cannot isolate a simple data-volume effect. These small-scale experiments do not constitute official TPC-DS qualification [2].

**Validation is expensive.** At SF20, exact checks took approximately 606 s for the original and 767 s for the candidate; the rewrite itself took 288 s. This cost dominated preparation and makes the advisor appropriate for repeated workloads rather than one-off queries. Copied/rebuilt files retain allocator history, so their allocated bytes do not establish compact-storage benefits.

**The recommendation is conditional.** Four paired rounds on a general workstation do not establish statistical significance. The 5% threshold is a policy choice, and cache/background effects can produce query-level variation. An isolated non-reproduction does not rule out full-workload cache interactions. The advisor handles one table, conservative SQL lineage and limited parameter diversity; it does not find a globally optimal multi-table design.

Pinned requirements, tests, the [protocol](../experiments/final-protocol.json), [audited results](../results/summaries/final-evaluation-20261126.json) and [reproduction instructions](../docs/reproduction.md) are in the repository. Generated warehouses remain outside Git. The implementation preserves experimental history and accepts a layout only when measured workload benefit, query regressions and preparation cost meet the declared constraints.

## REFERENCES

[1] BenchBox Project. *BenchBox v0.5.1*, [source repository](https://github.com/BenchBox-dev/benchbox). Upstream generation and static tuning capabilities are reused and credited.

[2] Transaction Processing Performance Council. [*TPC-DS Standard Specification*, Version 4.0.0](https://www.tpc.org/TPC_Documents_Current_Versions/pdf/TPC-DS_v4.0.0.pdf), November 2024. Clauses 3.1, 7.4 and 7.5 distinguish published scales, execution and qualification from this educational experiment.

[3] DuckDB. [*Indexing and zonemap performance documentation*, version 2.0](https://duckdb.org/docs/2.0/guides/performance/indexing).
