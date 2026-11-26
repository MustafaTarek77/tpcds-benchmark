# Reproduction and submission guide

The project is an educational TPC-DS reproduction, not an official qualified result.
The final protocol is recorded in [`experiments/final-protocol.json`](../experiments/final-protocol.json).

## Environment

Use Linux x86-64, Python 3.12, Git, internet access for pinned dependencies, and ample
disk space. The recorded host has about 30 GiB RAM. DuckDB uses four threads and a
4 GB memory setting; that setting does not bound all Python/process memory. Full
dataset generation, copied layouts and spill files require substantially more disk
space than one database. The capacity script reserves 100 GiB free disk.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt
.venv/bin/python -m pip install -r requirements-report.txt
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
```

`requirements-lock.txt` pins the tested benchmark environment and exact BenchBox Git
commit. `requirements-report.txt` adds PDF/chart utilities. No database server,
Docker, cloud account, API key or GPU is required. Linux parent-death cleanup is part
of the runner's process-isolation design.

## Read or rebuild the report without warehouse data

The committed summary JSONs are sufficient to redraw figures and rebuild the PDF:
The renderer reads [the reviewed Markdown](../report/report-content.md) and follows
the supplied technical-report reference. Install `fonts-liberation` through your
Linux distribution if its four Liberation Serif styles are unavailable. Full Times
New Roman files at `/mnt/c/Windows/Fonts` are used when available; otherwise the
Liberation Serif substitution is explicitly recorded in the build manifest.

```bash
.venv/bin/python scripts/build_report.py \
  --summary results/summaries/final-evaluation-20261126.json \
  --output-dir report/build/reproduced
```

This writes a PDF, Markdown source, PNG/SVG figures and a build manifest. It does not
execute SQL or independently reaudit database files that are absent from the ZIP.

## Repeat the four-scale experiment

Use fresh output names; the scripts reject existing generation paths so cached
files cannot silently appear as newly timed generation. The recorded capacity
investigation completed SF10 and SF20; an exploratory SF40 generation was cancelled
at the user's request to bound time. It is **not** evidence that SF40 is infeasible.
SF20 is the largest completed tested reference, not an absolute hardware maximum.
The following bounded reproduction tests only the two completed probe scales:

```bash
.venv/bin/python scripts/final_experiments.py capacity \
  --output-dir results/raw/reproduce-capacity \
  --start 10 --max-probes 2 --budget 600

.venv/bin/python scripts/final_experiments.py run \
  --capacity results/raw/reproduce-capacity/capacity.json \
  --output-dir results/raw/reproduce-four-scales --rounds 4

.venv/bin/python scripts/collect_evidence.py \
  --experiment-dir results/raw/reproduce-four-scales \
  --capacity results/raw/reproduce-capacity/capacity.json \
  --output results/summaries/reproduced-evaluation.json

.venv/bin/python scripts/build_report.py \
  --summary results/summaries/reproduced-evaluation.json \
  --output-dir report/build/reproduced-experiment
```

The scripts invoke BenchBox's bundled generator and loader, freeze all 99 templates
(103 SQL parts), derive dynamic votes, and compare the original with the date/item
candidate fixed from the pilots. Both layouts receive the same statistics policy.
Four paired rounds give 1,648 executions per scale, or 6,592 across four scales.
Result-value checks and independent parsing of generated `store_sales` data run
after timing. The latter compares count, quantity sum and exact net-paid cents.

If a host cannot complete a capacity probe within the declared budgets, the script
reports that boundary. Do not report an unfinished dataset or partial comparison as
a successful result. A different host may select another reference or require an
explicitly documented change of budget. The generator accepts exploratory scales
outside the official published scale points; no official TPC metric is computed.
The recorded SF20 populations are not monotonic relative to SF10 for several
tables (notably inventory/item/customer). Check actual cardinalities and investigate
generator behavior before treating nominal SF as a monotonic increase in every
table. This limits cross-scale interpretation without invalidating paired
within-dataset comparisons.

`collect_evidence.py --include-history` additionally reaudits the original local
pilot/follow-up databases. Omit it on a fresh machine: published historical context
comes from the versioned follow-up summary and is distinguished from newly audited
final runs. The final four-scale audit itself always checks its SQL/journals,
database fingerprints, archived code and recomputed decisions.

## Inspect runs and recovery

During a comparison, open the relevant scale's `comparison.log`. Each
`comparison/runs/round-XX/<layout>/` contains frozen SQL, `attempts.jsonl`, a CSV and
derived report. All attempts remain present. Deadlines are enforced outside the
DuckDB worker. Resume/retry can complete coverage, but cannot repair an interrupted
performance trial: use a fresh directory for a complete comparison.
The four-scale orchestration accepts `--resume` to reuse already completed immutable
comparisons after a later validation/reporting step fails. This never resumes or
relabels an interrupted timed trial; incomplete comparisons remain rejected.

See [`scripts/README.md`](../scripts/README.md) for runner, voting, construction,
comparison and follow-up commands. Parent pilot reports remain unchanged when a
follow-up is run. An explicitly acknowledged OS-only change creates fresh trials
and records both environments; engine, Python and runner changes remain rejected.

The source ZIP includes compact final-run evidence under `evidence/four-scales/`.
You can inspect a stored journal without having the warehouse database:

```bash
.venv/bin/python scripts/run_benchmark.py status \
  --run-dir evidence/four-scales/sf2/comparison/runs/round-01/original
```

Frozen bytes are checked within a run. Freshly generated DuckDB files and latencies
need not be byte-identical to historical files or timings; the procedure, workloads,
settings and validation criteria are what should be reproduced.

## Build the submission archive

After report generation:

```bash
.venv/bin/python scripts/package_submission.py \
  --experiment-dir results/raw/four-scales-20261126 \
  --output deliverables/tpcds-submission.zip
```

The ZIP contains source, requirements, tests, report, figures, summaries and compact
final journals/SQL/metadata. It excludes `.git`, `.venv`, generated warehouse data,
DuckDB files, temporary spills and credentials. Its manifest lists member hashes;
the adjacent JSON records the ZIP checksum. Input data is regenerated with the
pinned tooling. BenchBox is credited separately from project code, and its bundled
TPC notices remain applicable to its tools.
