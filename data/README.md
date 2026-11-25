# Local generated data

Generated contents of this directory are ignored; this README is tracked.
Use a separate directory and database per scale, for example
`data/sf1/warehouse.duckdb`, with spill files under `data/sf1/tmp/`.

The first SF1 smoke test generated files under `data/smoke-sf1/tpcds_sf1/`.
Its persistent database follows upstream's layout under the run root in
`results/raw/smoke-sf1-20261124T100001Z/databases/`. See
[the baseline commands](../baseline/README.md#first-real-sf1-smoke-test).
Validate any existing dataset before reuse.
