#!/usr/bin/env python3
"""Stage 11/12 isolation guard. Import and call enforce() before any DB access.

Default target is the isolated Stage 11 environment (nms_stage11_test, host
port 55434). Set NMS_TEST_TARGET=stage12 to run the unchanged Stage 11 live
regression suite against the isolated Stage 12 environment
(nms_stage12_test, host port 55436). Shared nms_test resources are never used.

The env file is read as data, never executed. Preflight runs with a small
environment allow-list, bounded by a timeout, and only sanitized stderr is
reported on refusal.
"""
import os
import re
import signal
import stat
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

TARGETS = {
    "stage11": {
        "env_file": ROOT / ".env.stage11-test",
        "db": "nms_stage11_test",
        "port": "55434",
        "preflight": [
            str(ROOT / "db" / "scripts" / "stage11-preflight.sh"),
            "--phase",
            "full",
        ],
    },
    "stage12": {
        "env_file": ROOT / ".env.stage12-test",
        "db": "nms_stage12_test",
        "port": "55436",
        "preflight": [
            str(ROOT / "db" / "scripts" / "stage12-preflight.sh"),
            "--mode",
            "rerun",
            "--phase",
            "full",
            "--strict-url",
        ],
    },
}

PREFLIGHT_TIMEOUT_SECONDS = 300
TERMINATION_GRACE_SECONDS = 10
ENV_MAX_BYTES = 64 * 1024
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
BASE_ENV_KEYS = (
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "PYTHONUNBUFFERED",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONHASHSEED",
)
SENSITIVE_ENV_KEYS = frozenset(
    {
        "PGHOSTADDR",
        "CALLER_DATABASE_URL",
        "STAGE12_MAIN_DATABASE_URL",
        "STAGE12_RUNNER_FAILURE_DATABASE_URL",
        "DOCKER_AUTH_CONFIG",
    }
)
DIAGNOSTIC_PREFIXES = (
    "stage11-preflight: refused:",
    "stage12-preflight: refused:",
)
SENSITIVE_DIAGNOSTIC_TOKENS = (
    "postgres://",
    "postgresql://",
    "password=",
    "pgpassword=",
    "database_url=",
)

_enforced = False
_enforced_target = None


def _target():
    target = os.environ.get("NMS_TEST_TARGET", "stage11")
    if target not in TARGETS:
        raise RuntimeError(f"stage11 guard: invalid NMS_TEST_TARGET {target!r}")
    return target, TARGETS[target]


def _read_env_text(path):
    if not hasattr(os, "O_NONBLOCK"):
        raise RuntimeError("stage11 guard: nonblocking env-file open is unavailable")
    if not hasattr(os, "O_NOFOLLOW"):
        raise RuntimeError("stage11 guard: no-follow env-file open is unavailable")
    flags = (
        os.O_RDONLY
        | os.O_NONBLOCK
        | getattr(os, "O_CLOEXEC", 0)
        | os.O_NOFOLLOW
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise RuntimeError(
            f"stage11 guard: env file is missing or unsafe: {path.name}"
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError("stage11 guard: env file must be a regular file")
        if st.st_uid != os.geteuid():
            raise RuntimeError("stage11 guard: env file owner is not the effective user")
        if st.st_nlink != 1:
            raise RuntimeError("stage11 guard: env file has an unsafe link count")
        mode = stat.S_IMODE(st.st_mode)
        if mode & 0o077:
            raise RuntimeError(
                "stage11 guard: env file permissions must be 0600 or stricter"
            )
        if not mode & 0o400:
            raise RuntimeError("stage11 guard: env file must be readable by its owner")
        if st.st_size > ENV_MAX_BYTES:
            raise RuntimeError("stage11 guard: env file is too large")
        try:
            path_st = os.stat(path, follow_symlinks=False)
        except OSError as exc:
            raise RuntimeError("stage11 guard: env file changed while opening") from exc
        if (path_st.st_dev, path_st.st_ino) != (st.st_dev, st.st_ino):
            raise RuntimeError("stage11 guard: env file changed while opening")
        chunks = []
        remaining = ENV_MAX_BYTES + 1
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
    finally:
        os.close(fd)
    try:
        path_st = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise RuntimeError("stage11 guard: env file changed while reading") from exc
    if (
        not stat.S_ISREG(path_st.st_mode)
        or (path_st.st_dev, path_st.st_ino, path_st.st_nlink)
        != (st.st_dev, st.st_ino, 1)
    ):
        raise RuntimeError("stage11 guard: env file changed while reading")
    if len(data) > ENV_MAX_BYTES:
        raise RuntimeError("stage11 guard: env file is too large")
    if b"\x00" in data or b"\r" in data:
        raise RuntimeError("stage11 guard: env file contains forbidden control characters")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RuntimeError("stage11 guard: env file is not valid UTF-8") from exc


def _parse_database_url(text):
    found = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise RuntimeError("stage11 guard: malformed line in env file")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise RuntimeError("stage11 guard: malformed key in env file")
        if key != "DATABASE_URL":
            continue
        if found is not None:
            raise RuntimeError("stage11 guard: duplicate DATABASE_URL in env file")
        if not value:
            raise RuntimeError("stage11 guard: DATABASE_URL is empty")
        found = value
    if found is None:
        raise RuntimeError("stage11 guard: DATABASE_URL is missing from env file")
    return found


def _validate_target_url(url, target, config):
    try:
        parts = urllib.parse.urlsplit(url)
        port = str(parts.port or "")
    except ValueError as exc:
        raise RuntimeError(
            f"stage11 guard: DATABASE_URL is not the isolated {target} target"
        ) from exc
    if parts.scheme not in ("postgres", "postgresql"):
        raise RuntimeError(
            f"stage11 guard: DATABASE_URL is not the isolated {target} target"
        )
    if parts.hostname not in ("localhost", "127.0.0.1"):
        raise RuntimeError(
            f"stage11 guard: DATABASE_URL is not the isolated {target} target"
        )
    if parts.path.lstrip("/") != config["db"] or port != config["port"]:
        raise RuntimeError(
            f"stage11 guard: DATABASE_URL is not the isolated {target} target"
        )
    if not parts.username or parts.password is None:
        raise RuntimeError("stage11 guard: DATABASE_URL credentials are incomplete")


def _preflight_env(url):
    child = {key: os.environ[key] for key in BASE_ENV_KEYS if key in os.environ}
    child["PATH"] = SAFE_PATH
    child["DATABASE_URL"] = url
    return child


def _terminate_process_group(proc):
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


def _scrub_process_env():
    for key in list(os.environ):
        if (
            key in SENSITIVE_ENV_KEYS
            or key in ("DATABASE_URL", "POSTGRES_PASSWORD")
            or key.startswith(("PG", "DOCKER_", "COMPOSE_"))
        ):
            os.environ.pop(key, None)


def _sanitize_diagnostic(text):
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


def enforce():
    """Idempotent in-process guard. Raises RuntimeError on any violation."""
    global _enforced, _enforced_target
    target, config = _target()
    if _enforced:
        if target != _enforced_target:
            raise RuntimeError(
                "stage11 guard: NMS_TEST_TARGET changed after enforcement"
            )
        return
    url = _parse_database_url(_read_env_text(config["env_file"]))
    _validate_target_url(url, target, config)
    current = os.environ.get("DATABASE_URL", "")
    if current and current != url:
        raise RuntimeError(f"stage11 guard: DATABASE_URL conflicts with {target}")
    os.environ["DATABASE_URL"] = url
    try:
        proc = subprocess.Popen(
            config["preflight"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=_preflight_env(url),
            start_new_session=True,
        )
    except OSError as exc:
        _scrub_process_env()
        raise RuntimeError("stage11 guard: preflight could not be executed") from exc
    try:
        _, preflight_stderr = proc.communicate(timeout=PREFLIGHT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc)
        try:
            proc.communicate(timeout=TERMINATION_GRACE_SECONDS)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        _scrub_process_env()
        raise RuntimeError(
            "stage11 guard: preflight exceeded the "
            f"{PREFLIGHT_TIMEOUT_SECONDS}s timeout"
        )
    if proc.returncode != 0:
        _scrub_process_env()
        for line in _sanitize_diagnostic(preflight_stderr):
            sys.stderr.write(f"{line}\n")
        raise RuntimeError(f"stage11 guard: {target} preflight (full) refused")
    _scrub_process_env()
    os.environ["DATABASE_URL"] = url
    _enforced_target = target
    _enforced = True
