# TPC-DS specification notes

Reviewed against Version 4.0.0 (November 2024), clauses below. This is a scoped
review for an educational reproduction, not a qualification audit.

Official reference specified by the plan:
[TPC-DS 4.0.0 specification](https://www.tpc.org/TPC_Documents_Current_Versions/pdf/TPC-DS_v4.0.0.pdf).

| Specification area | Reading | Project treatment |
| --- | --- | --- |
| Warehouse schema and physical design | Clauses 2 and 2.5 | BenchBox-generated schema; one-table ordered-copy experiment, outside official qualification. |
| Scaling | Clauses 3.1.1–3.1.3, p.43 | Published Version 4 scale points start at SF1000. Our smaller course datasets are exploratory, even when supported by the tools. SF describes raw generated volume, not compressed DuckDB file bytes. |
| Query parameterization | Clauses 4 and 7.1.12 | Generate selected template instances through pinned dsqgen; freeze exact SQL. Multipart templates produce multiple SQL parts. |
| Execution and timing | Clauses 7.2 and 7.4 | Disclose settings and measure complete result retrieval. Our single-user warm rounds omit the prescribed throughput/maintenance sequence. |
| Qualification | Clauses 7.5.2–7.5.3, p.78 | Official qualification uses specified output/precision rules. Layout-to-layout comparison and independent input aggregates are narrower checks. |
| Metrics | Clause 7.6 | Report ordinary latencies and observed file sizes, never QphDS or price/performance claims. |

Do not infer official compliance from query availability or from the extension name.
Source: [TPC-DS 4.0.0 specification](https://www.tpc.org/TPC_Documents_Current_Versions/pdf/TPC-DS_v4.0.0.pdf).
