#!/usr/bin/env python3
"""Stage 11 isolation guard. Import and call enforce() before any DB access.

Fail-closed: refuses to proceed unless the Stage 11 preflight passes for the
isolated environment (database nms_stage11_test, host port 55434). Never
touches the shared nms_test resources.
"""
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env.stage11-test"

EXPECTED_DB = "nms_stage11_test"
EXPECTED_PORT = "55434"
ENV_KEYS = (
    "DATABASE_URL",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "STAGE11_POSTGRES_PORT",
    "STAGE11_EXPECTED_DB",
    "STAGE11_EXPECTED_PORT",
)

_enforced = False


def _parse_env_file(path):
    values = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip("'\"")
    return values


def enforce():
    """Idempotent in-process guard. Raises RuntimeError on any violation."""
    global _enforced
    if _enforced:
        return
    if not ENV_FILE.is_file():
        raise RuntimeError(f"stage11 guard: missing {ENV_FILE} (copy .env.stage11-test.example)")
    file_values = _parse_env_file(ENV_FILE)
    for key in ENV_KEYS:
        want = file_values.get(key, "")
        have = os.environ.get(key, "")
        if have and want and have != want:
            raise RuntimeError(f"stage11 guard: {key} conflicts with {ENV_FILE}")
        if want:
            os.environ[key] = want
    url = os.environ.get("DATABASE_URL", "")
    try:
        parts = urllib.parse.urlsplit(url)
        port = str(parts.port or "")
    except ValueError:
        parts, port = None, ""
    if parts is None or parts.path.lstrip("/") != EXPECTED_DB or port != EXPECTED_PORT:
        raise RuntimeError("stage11 guard: DATABASE_URL is not the isolated Stage 11 target")
    proc = subprocess.run(
        [str(ROOT / "db" / "scripts" / "stage11-preflight.sh"), "--phase", "full"],
        capture_output=True,
        text=True,
        env=os.environ,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise RuntimeError("stage11 guard: preflight (full) refused")
    _enforced = True
