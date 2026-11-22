#!/usr/bin/env python3
"""Stage 12 isolation guard.

Importing this module enforces the guard before test module code can execute.
The guard loads and validates the local env file with stage12_env, verifies
runner-failure approval when requested, and runs the Stage 12 preflight. On
every failure path it scrubs DATABASE_URL and related secrets, and it emits
only sanitized preflight diagnostics. It never prints env contents or
connection strings.

Modes:
  rerun           Main database nms_stage12_test only.
  runner-failure  The main environment must pass identity checks, an explicit
                  approval file is required, and child tests receive only the
                  nms_stage12_test_runner_fail database URL.

The mode must be selected explicitly with STAGE12_GUARD_MODE before import.
Import-time enforcement runs once. A later enforce() call with a different
mode or phase fails instead of silently returning.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from pathlib import Path

import stage12_env

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env.stage12-test"
PREFLIGHT = ROOT / "db" / "scripts" / "stage12-preflight.sh"
PREFLIGHT_TIMEOUT_SECONDS = 300
TERMINATION_GRACE_SECONDS = 10
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
SENSITIVE_ENV_KEYS = frozenset(
    {
        "PGHOSTADDR",
        "CALLER_DATABASE_URL",
        "STAGE12_MAIN_DATABASE_URL",
        "STAGE12_RUNNER_FAILURE_DATABASE_URL",
        "DOCKER_AUTH_CONFIG",
    }
)
DIAGNOSTIC_PREFIXES = ("stage12-preflight: refused:",)
SENSITIVE_DIAGNOSTIC_TOKENS = (
    "postgres://",
    "postgresql://",
    "password=",
    "pgpassword=",
    "database_url=",
)

VALID_MODES = stage12_env.VALID_MODES
VALID_PHASES = stage12_env.VALID_PHASES

_enforced = False
_enforced_mode: str | None = None
_enforced_phase: str | None = None


def _preflight_env() -> dict[str, str]:
    child = {
        key: os.environ[key]
        for key in stage12_env.BASE_ENV_KEYS
        if key in os.environ
    }
    child["PATH"] = SAFE_PATH
    return child


def _scrub_process_env() -> None:
    for key in list(os.environ):
        if (
            key in SENSITIVE_ENV_KEYS
            or key in ("DATABASE_URL", "POSTGRES_PASSWORD")
            or key.startswith(("PG", "DOCKER_", "COMPOSE_"))
        ):
            os.environ.pop(key, None)


def _sanitize_diagnostic(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        line = raw.replace("\x00", "").replace("\r", "")
        line = re.sub(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]", "", line)
        if not line.startswith(DIAGNOSTIC_PREFIXES):
            continue
        if any(token in line.lower() for token in SENSITIVE_DIAGNOSTIC_TOKENS):
            continue
        lines.append(line)
    return lines


def _terminate_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=TERMINATION_GRACE_SECONDS)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=TERMINATION_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def enforce(
    mode: str | None = None,
    phase: str = "full",
    approval_file: str | None = None,
) -> str:
    """Enforce the guard once per process. Raises Stage12Error on refusal."""
    global _enforced, _enforced_mode, _enforced_phase

    requested = mode if mode is not None else os.environ.get("STAGE12_GUARD_MODE", "")
    if requested not in VALID_MODES:
        _scrub_process_env()
        raise stage12_env.Stage12Error(f"stage12 guard: invalid mode {requested!r}")
    if phase not in VALID_PHASES:
        _scrub_process_env()
        raise stage12_env.Stage12Error(f"stage12 guard: invalid phase {phase!r}")

    if _enforced:
        if requested != _enforced_mode or phase != _enforced_phase:
            _scrub_process_env()
            raise stage12_env.Stage12Error(
                "stage12 guard: conflicting mode or phase requested after enforcement"
            )
        return requested

    try:
        values = stage12_env.load_env_file(ENV_FILE)
        config = stage12_env.validate_env_values(values)

        approval_path: Path | None = None
        if requested == "runner-failure":
            explicit = approval_file or os.environ.get("STAGE12_APPROVAL_FILE")
            approval_path = stage12_env.resolve_approval_path(explicit)
            stage12_env.validate_approval_file(approval_path)

        expected_url = (
            config.values["DATABASE_URL"]
            if requested == "rerun"
            else config.values["STAGE12_RUNNER_FAILURE_DATABASE_URL"]
        )
        current = os.environ.get("DATABASE_URL")
        if current and current != expected_url:
            _scrub_process_env()
            raise stage12_env.Stage12Error(
                "stage12 guard: DATABASE_URL conflicts with the selected mode"
            )
    except BaseException:
        _scrub_process_env()
        raise

    _scrub_process_env()
    os.environ["DATABASE_URL"] = expected_url
    os.environ["STAGE12_GUARD_MODE"] = requested
    os.environ.pop("STAGE12_MAIN_DATABASE_URL", None)

    command = [str(PREFLIGHT), "--mode", requested, "--phase", phase]
    if approval_path is not None:
        command.extend(["--approval-file", str(approval_path)])
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_preflight_env(),
            start_new_session=True,
        )
    except OSError as exc:
        _scrub_process_env()
        raise stage12_env.Stage12Error(
            "stage12 guard: preflight could not be executed"
        ) from exc
    except BaseException:
        _scrub_process_env()
        raise
    try:
        _, preflight_stderr = proc.communicate(timeout=PREFLIGHT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc)
        try:
            proc.communicate(timeout=TERMINATION_GRACE_SECONDS)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        _scrub_process_env()
        raise stage12_env.Stage12Error(
            "stage12 guard: preflight exceeded the "
            f"{PREFLIGHT_TIMEOUT_SECONDS}s timeout"
        )
    except BaseException:
        _scrub_process_env()
        raise
    if proc.returncode != 0:
        _scrub_process_env()
        for line in _sanitize_diagnostic(preflight_stderr):
            sys.stderr.write(f"{line}\n")
        raise stage12_env.Stage12Error("stage12 guard: preflight refused")

    _scrub_process_env()
    os.environ["DATABASE_URL"] = expected_url
    os.environ["STAGE12_GUARD_MODE"] = requested
    _enforced = True
    _enforced_mode = requested
    _enforced_phase = phase
    return requested


def enforced_mode() -> str | None:
    return _enforced_mode


def enforced_phase() -> str | None:
    return _enforced_phase


# Import-time enforcement is intentional: tests must not reach a database by
# importing this module and forgetting to call enforce().
enforce()
