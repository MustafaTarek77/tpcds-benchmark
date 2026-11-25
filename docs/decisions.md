# Decision log

| Decision | Status | Reason / follow-up |
| --- | --- | --- |
| DuckDB as initial engine | Accepted | Preferred in `PLAN.md`; revisit if baseline feasibility exposes a blocker. |
| Python virtual environment | Implemented | Keep dependencies local to the project. |
| DuckDB 2.0.0 initial pin | Provisionally accepted | Installed and extension loaded locally; baseline compatibility still needs a reproduction run. |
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
| Reference scale and smaller scales | Pending | Measure capacity and verify generator-supported scales. |
| Timing, cache, timeout, and repetition protocol | Pending | Finalize after baseline reproduction. |
