#!/usr/bin/env bash
# Run the unchanged Stage 11 live regression suite against the isolated Stage 12
# environment. Migrations 01-11 are not modified; this proves they still pass
# after migration 12 is applied. Shared Stage 11/nms_test resources are denied
# by the target-aware guard.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

if [ -n "${STAGE11_ENV_FILE:-}" ]; then
  echo "stage11-regression-suite: STAGE11_ENV_FILE is not valid for the Stage 12 target" >&2
  exit 2
fi

export NMS_TEST_TARGET=stage12
"$ROOT/db/scripts/stage12-preflight.sh" --mode rerun --phase full

TESTS=(
  test_01_04.py
  test_05_jobs.py
  test_06_hypertables.py
  test_07_events_alerts.py
  test_08_discovery_topo.py
  test_09_users_security.py
  test_10_ops.py
  test_11_rls.py
)

for test in "${TESTS[@]}"; do
  echo "== stage11 regression: $test =="
  python3 -B "$ROOT/db/tests/$test"
done
