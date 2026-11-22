#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

FAIL=0
ok() { echo "OK: $1"; }
bad() { echo "FAIL: $1"; FAIL=1; }

check_bash() {
  local file="$1"
  if bash -n "$file" >/dev/null 2>&1; then
    ok "bash syntax: $file"
  else
    bad "bash syntax: $file"
  fi
}

check_bash db/scripts/s12gate2-migrate.sh
check_bash db/scripts/s12gate2-psql-docker.sh
check_bash db/scripts/s12gate2-static-check.sh
check_bash scripts/s12gate2-run.sh

if PYTHONDONTWRITEBYTECODE=1 python3 -B - <<'PY'
import ast
from pathlib import Path

errors = []
for path in sorted(Path("db/tests").glob("s12gate2*.py")):
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        errors.append(f"{path}: {exc}")
for path in sorted(Path("db/tests").glob("test_s12gate2*.py")):
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        errors.append(f"{path}: {exc}")
for name in ("stage12_migration12_approval.py", "stage12_passfile.py", "stage12_stale_temps.py"):
    path = Path("db/tests") / name
    try:
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as exc:
        errors.append(f"{path}: {exc}")
if errors:
    print("\n".join(errors))
    raise SystemExit(1)
print("OK: Python AST/syntax for nms-s12gate2 modules")
PY
then
  :
else
  bad "Python AST/syntax for nms-s12gate2 modules"
fi

if PYTHONDONTWRITEBYTECODE=1 python3 -B db/tests/test_s12gate2_controls.py; then
  ok "non-mutating wrapper/guard/source controls"
else
  bad "non-mutating wrapper/guard/source controls"
fi

if git check-ignore -q -- .env.s12gate2; then
  ok ".env.s12gate2 is gitignored"
else
  bad ".env.s12gate2 is not gitignored"
fi
if git check-ignore -q -- .s12gate2-pgpass-test; then
  ok "gate2 passfiles are gitignored"
else
  bad "gate2 passfiles are not gitignored"
fi
if git check-ignore -q -- .tmp-s12gate2-migrate-test.sql; then
  ok "gate2 migration temp files are gitignored"
else
  bad "gate2 migration temp files are not gitignored"
fi
if git ls-files --error-unmatch -- .env.s12gate2 >/dev/null 2>&1; then
  bad ".env.s12gate2 is tracked"
else
  ok ".env.s12gate2 is not tracked"
fi

if [ -f .env.s12gate2 ]; then
  if [ -L .env.s12gate2 ]; then
    bad ".env.s12gate2 is a symlink"
  else
    mode="$(stat -c '%a' -- .env.s12gate2)"
    uid="$(stat -c '%u' -- .env.s12gate2)"
    mode_oct=$((8#$mode))
    [ "$uid" = "$(id -u)" ] && ok ".env.s12gate2 owner is the effective user" || bad ".env.s12gate2 owner mismatch"
    if (( (mode_oct & 63) == 0 )) && (( (mode_oct & 256) != 0 )); then
      ok ".env.s12gate2 mode is 0600 or stricter"
    else
      bad ".env.s12gate2 mode is not 0600 or stricter"
    fi
  fi
else
  ok ".env.s12gate2 is absent (execution not started)"
fi

if git diff --check >/dev/null 2>&1; then
  ok "git diff --check"
else
  bad "git diff --check"
fi

echo
if [ "$FAIL" -eq 0 ]; then
  echo "s12gate2-static-check: OK"
else
  echo "s12gate2-static-check: FAILED"
fi
exit "$FAIL"
