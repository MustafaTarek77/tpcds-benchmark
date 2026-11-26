#!/usr/bin/env bash
# Experiments and tests only. Render/package separately; no model/API calls.
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
TASK_PYTHON="$PROJECT_ROOT/.venv/bin/python"
echo '[1/4] Preparing a fresh path for any interrupted comparison'
"$TASK_PYTHON" scripts/manage_storage.py --prepare
echo '[2/4] Completing SF10/SF20; completed SF2/SF4 are preserved'
"$TASK_PYTHON" scripts/final_experiments.py run \
  --capacity results/raw/capacity-20261126/capacity.json \
  --output-dir results/raw/four-scales-20261126 --rounds 4 --resume
echo '[3/4] Auditing final journals, SQL, databases and result values'
"$TASK_PYTHON" scripts/collect_evidence.py \
  --experiment-dir results/raw/four-scales-20261126 \
  --capacity results/raw/capacity-20261126/capacity.json
echo '[4/4] Running the complete software test suite'
"$TASK_PYTHON" -m unittest discover -s tests -v 2>&1 | tee results/raw/final-software-tests.log
"$TASK_PYTHON" -m pip check
echo 'DONE: experiments, audited results and tests.'
echo 'Results: results/summaries/final-evaluation-20261126.json'
echo 'Render/package separately with scripts/build_report.py and scripts/package_submission.py.'
