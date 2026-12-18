#!/usr/bin/env bash
# Regression check for #434: the tests that ingest generated media must never probe a half-written file.
# Runs them under xdist (-n 4) several times in a row; any failure stops it. Usage: scripts/ci/repeat_media_tests.sh [rounds]
set -euo pipefail
cd "$(dirname "$0")/../.."
rounds="${1:-5}"
for i in $(seq 1 "$rounds"); do
  echo "== round $i/$rounds"
  uv run pytest -q -n 4 -p no:cacheprovider \
    tests/test_redact.py tests/test_signoff.py tests/test_broll_stage.py tests/test_media_duration.py
done
