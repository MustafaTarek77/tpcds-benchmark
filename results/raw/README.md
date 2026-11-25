# Raw experiment evidence

Detailed outputs under this directory are ignored; this README is tracked.
Use a unique directory per run containing machine/software/configuration metadata,
dataset generation/loading metrics, validation outcomes, and per-query records.

Preserve previous runs and retain errors and timeouts. Record run IDs and archive
locations when generating the report. The first real smoke test is stored under
`smoke-sf1-20261124T100001Z/`; its small versioned summary is under
`results/summaries/`. That run also contains the persistent database in upstream's
`databases/` subdirectory. Raw files are local and are not included in a fresh clone.

`coverage-sf1-20261124T102253Z/` contains the full 99-ID coverage run: an isolated
database copy, console log, native JSON results, environment/completion records,
and independent dataset row counts. The original smoke database was unchanged.
