#!/usr/bin/env python3
"""Pure Stage 12 environment, approval, manifest, and Compose validators.

This module never imports the Stage 12 guard and never executes shell content
from an env file. All validators are fail-closed and avoid printing values that
may be secrets. The only database access is the explicit, read-only
--check-live-db identity check; every other code path is pure and offline.
"""
from __future__ import annotations

import errno
import os
import re
import stat
import sys
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

EXPECTED_DB = "nms_stage12_test"
FAILURE_DB = "nms_stage12_test_runner_fail"
EXPECTED_PORT = "55436"
EXPECTED_PROJECT = "nms-stage12-test"
EXPECTED_SERVICE = "db-stage12-test"
EXPECTED_CONTAINER = "nms-db-stage12-test"
EXPECTED_VOLUME = "nms-pgdata-stage12-test"
EXPECTED_VOLUME_LABEL = "pgdata-stage12-test"
EXPECTED_IMAGE = "timescale/timescaledb:2.15.3-pg16"
ALLOWED_HOSTS = {"localhost", "127.0.0.1"}
VALID_MODES = {"rerun", "runner-failure"}
VALID_PHASES = {"pre", "full"}

ENV_KEYS = (
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "STAGE12_POSTGRES_PORT",
    "STAGE12_EXPECTED_DB",
    "STAGE12_EXPECTED_PORT",
    "STAGE12_EXPECTED_PROJECT",
    "STAGE12_EXPECTED_SERVICE",
    "STAGE12_EXPECTED_CONTAINER",
    "STAGE12_EXPECTED_VOLUME",
    "STAGE12_EXPECTED_VOLUME_LABEL",
    "STAGE12_EXPECTED_IMAGE",
    "DATABASE_URL",
    "STAGE12_RUNNER_FAILURE_DATABASE_URL",
)
BASE_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "PYTHONUNBUFFERED",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONHASHSEED",
)
ENV_MAX_BYTES = 64 * 1024
APPROVAL_MAX_BYTES = 4096
APPROVAL_FUTURE_SKEW = timedelta(minutes=5)
APPROVAL_MAX_AGE = timedelta(hours=24)
APPROVAL_NAME = "runner-failure.approval"
MANIFEST_NAME = "stage12_tests.manifest"

COMPOSE_TOP_LEVEL_KEYS = frozenset({"name", "services", "volumes"})
COMPOSE_SERVICE_KEYS = frozenset(
    {
        "image",
        "container_name",
        "restart",
        "labels",
        "environment",
        "ports",
        "volumes",
        "healthcheck",
        "tmpfs",
    }
)
COMPOSE_ENVIRONMENT_KEYS = frozenset(
    {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "TIMESCALEDB_TELEMETRY"}
)
COMPOSE_LABEL_KEYS = frozenset(
    {"com.docker.compose.project", "com.docker.compose.service"}
)
COMPOSE_VOLUME_KEYS = frozenset({"name", "labels"})
COMPOSE_VOLUME_LABEL_KEYS = frozenset(
    {"com.docker.compose.project", "com.docker.compose.volume"}
)
COMPOSE_HEALTHCHECK_KEYS = frozenset(
    {"test", "interval", "timeout", "retries", "start_period"}
)
COMPOSE_HEALTHCHECK_VALUES = {
    "interval": "5s",
    "timeout": "5s",
    "retries": 20,
    "start_period": "10s",
}
COMPOSE_PUBLISHED_PORTS = ["127.0.0.1:55436:5432"]
COMPOSE_DATA_VOLUMES = ["pgdata-stage12-test:/var/lib/postgresql/data"]
COMPOSE_TMPFS = ["/tmp"]
COMPOSE_RESTART = "no"
LIVE_DB_TARGETS = frozenset({EXPECTED_DB, FAILURE_DB})


class Stage12Error(RuntimeError):
    """A fail-closed Stage 12 validation error."""


@dataclass(frozen=True)
class DbUrl:
    scheme: str
    username: str
    password: str
    hostname: str
    port: int
    database: str


@dataclass(frozen=True)
class Stage12Config:
    values: dict[str, str]
    main_url: DbUrl
    failure_url: DbUrl


def _require_no_follow(label: str) -> int:
    if not hasattr(os, "O_NOFOLLOW"):
        raise Stage12Error(f"{label}: safe no-follow file access is unavailable")
    return os.O_RDONLY | os.O_NOFOLLOW


def _open_regular_nofollow(path: Path) -> tuple[int, os.stat_result]:
    flags = _require_no_follow(path.name)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise Stage12Error(f"{path.name}: cannot open regular file") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Stage12Error(f"{path.name}: not a regular file")
        return fd, st
    except Exception:
        os.close(fd)
        raise


def _open_validated_regular(
    path: Path,
    label: str,
    *,
    owner: int,
    mode_policy: Callable[[os.stat_result], None],
) -> tuple[int, os.stat_result]:
    flags = _require_no_follow(label)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Stage12Error(f"{label} must not be a symlink") from exc
        if exc.errno == errno.ENOENT:
            raise Stage12Error(f"{label} is missing") from exc
        raise Stage12Error(f"{label} cannot be opened") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Stage12Error(f"{label} must be a regular file")
        if st.st_uid != owner:
            raise Stage12Error(f"{label} owner does not match the effective user")
        mode_policy(st)
        return fd, st
    except Exception:
        os.close(fd)
        raise


def _read_fd(fd: int, st: os.stat_result, max_bytes: int, label: str) -> bytes:
    if st.st_size > max_bytes:
        raise Stage12Error(f"{label} is too large")
    data = os.read(fd, max_bytes + 1)
    if len(data) > max_bytes:
        raise Stage12Error(f"{label} is too large")
    return data


def _env_mode_policy(st: os.stat_result) -> None:
    mode = stat.S_IMODE(st.st_mode)
    if mode & 0o077:
        raise Stage12Error("env file permissions must be 0600 or stricter")
    if not mode & 0o400:
        raise Stage12Error("env file must be readable by its owner")


def _approval_mode_policy(st: os.stat_result) -> None:
    if stat.S_IMODE(st.st_mode) != 0o600:
        raise Stage12Error("runner-failure approval file permissions must be 0600")


def _passfile_mode_policy(st: os.stat_result) -> None:
    if stat.S_IMODE(st.st_mode) != 0o600:
        raise Stage12Error("PGPASSFILE permissions must be 0600")


def validate_passfile(path: Path, euid: int | None = None) -> None:
    if not path.is_absolute():
        raise Stage12Error("PGPASSFILE must be an absolute path")
    owner = os.geteuid() if euid is None else euid
    fd, st = _open_validated_regular(
        path, "PGPASSFILE", owner=owner, mode_policy=_passfile_mode_policy
    )
    try:
        data = _read_fd(fd, st, 64 * 1024, "PGPASSFILE")
    finally:
        os.close(fd)
    if not data:
        raise Stage12Error("PGPASSFILE is empty")


def _read_regular_nofollow(path: Path, max_bytes: int) -> tuple[bytes, os.stat_result]:
    fd, st = _open_regular_nofollow(path)
    try:
        return _read_fd(fd, st, max_bytes, path.name), st
    finally:
        os.close(fd)


def validate_env_file_safety(path: Path, euid: int | None = None) -> None:
    owner = os.geteuid() if euid is None else euid
    fd, _ = _open_validated_regular(
        path, "env file", owner=owner, mode_policy=_env_mode_policy
    )
    os.close(fd)


def parse_env_text(text: str) -> dict[str, str]:
    if "\x00" in text or "\r" in text:
        raise Stage12Error("env file contains forbidden control characters")
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise Stage12Error("malformed line in env file")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise Stage12Error("malformed key in env file")
        if key not in ENV_KEYS:
            raise Stage12Error(f"unexpected key in env file: {key}")
        if key in values:
            raise Stage12Error(f"duplicate key in env file: {key}")
        if not value:
            raise Stage12Error(f"empty value in env file: {key}")
        values[key] = value
    missing = [key for key in ENV_KEYS if key not in values]
    if missing:
        raise Stage12Error(f"required key missing from env file: {missing[0]}")
    return values


def load_env_file(path: Path, euid: int | None = None) -> dict[str, str]:
    owner = os.geteuid() if euid is None else euid
    fd, st = _open_validated_regular(
        path, "env file", owner=owner, mode_policy=_env_mode_policy
    )
    try:
        data = _read_fd(fd, st, ENV_MAX_BYTES, "env file")
    finally:
        os.close(fd)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Stage12Error("env file is not valid UTF-8") from exc
    return parse_env_text(text)


def assert_password_quality(password: str) -> None:
    if len(password) < 16:
        raise Stage12Error("POSTGRES_PASSWORD is too short")
    allowed = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~-"
    if any(ch not in allowed for ch in password):
        raise Stage12Error("POSTGRES_PASSWORD uses reserved characters")
    lower = password.lower()
    if lower in {"password", "postgres", "test", "nms", "stage12", "stage12-test"}:
        raise Stage12Error("POSTGRES_PASSWORD is a default placeholder")
    placeholders = (
        "change-me",
        "change_me",
        "changeme",
        "placeholder",
        "example",
        "test-only",
        "test_only",
        "testonly",
    )
    if any(token in lower for token in placeholders):
        raise Stage12Error("POSTGRES_PASSWORD is a placeholder")


def parse_database_url(
    value: str,
    expected_db: str,
    label: str,
    expected_user: str,
    expected_password: str,
) -> DbUrl:
    try:
        parts = urllib.parse.urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise Stage12Error(f"{label} is malformed") from exc
    if parts.scheme not in ("postgres", "postgresql"):
        raise Stage12Error(f"{label} has an unsupported scheme")
    if parts.hostname not in ALLOWED_HOSTS:
        raise Stage12Error(f"{label} host is not approved")
    if port != int(EXPECTED_PORT):
        raise Stage12Error(f"{label} port must be {EXPECTED_PORT}")
    if parts.path != f"/{expected_db}":
        raise Stage12Error(f"{label} database must be {expected_db}")
    if parts.query or parts.fragment:
        raise Stage12Error(f"{label} must not contain query or fragment parts")
    if not parts.username or parts.password is None:
        raise Stage12Error(f"{label} credentials are missing")
    if parts.username != expected_user:
        raise Stage12Error(f"{label} user does not match POSTGRES_USER")
    if parts.password != expected_password:
        raise Stage12Error(f"{label} password does not match POSTGRES_PASSWORD")
    return DbUrl(
        scheme=parts.scheme,
        username=parts.username,
        password=parts.password,
        hostname=parts.hostname,
        port=port,
        database=parts.path[1:],
    )


def validate_env_values(values: dict[str, str]) -> Stage12Config:
    missing = [key for key in ENV_KEYS if not values.get(key)]
    if missing:
        raise Stage12Error(f"required key missing from env file: {missing[0]}")
    assert_password_quality(values["POSTGRES_PASSWORD"])
    expected = {
        "POSTGRES_DB": EXPECTED_DB,
        "STAGE12_EXPECTED_DB": EXPECTED_DB,
        "STAGE12_EXPECTED_PORT": EXPECTED_PORT,
        "STAGE12_POSTGRES_PORT": EXPECTED_PORT,
        "STAGE12_EXPECTED_PROJECT": EXPECTED_PROJECT,
        "STAGE12_EXPECTED_SERVICE": EXPECTED_SERVICE,
        "STAGE12_EXPECTED_CONTAINER": EXPECTED_CONTAINER,
        "STAGE12_EXPECTED_VOLUME": EXPECTED_VOLUME,
        "STAGE12_EXPECTED_VOLUME_LABEL": EXPECTED_VOLUME_LABEL,
        "STAGE12_EXPECTED_IMAGE": EXPECTED_IMAGE,
    }
    for key, want in expected.items():
        if values[key] != want:
            raise Stage12Error(f"{key} does not match the approved Stage 12 identity")
    main_url = parse_database_url(
        values["DATABASE_URL"],
        EXPECTED_DB,
        "DATABASE_URL",
        values["POSTGRES_USER"],
        values["POSTGRES_PASSWORD"],
    )
    failure_url = parse_database_url(
        values["STAGE12_RUNNER_FAILURE_DATABASE_URL"],
        FAILURE_DB,
        "runner-failure DATABASE_URL",
        values["POSTGRES_USER"],
        values["POSTGRES_PASSWORD"],
    )
    if values["STAGE12_RUNNER_FAILURE_DATABASE_URL"] == values["DATABASE_URL"]:
        raise Stage12Error("runner-failure target must not be the main database")
    if failure_url.database != FAILURE_DB or failure_url.database == main_url.database:
        raise Stage12Error(f"runner-failure target must be {FAILURE_DB}")
    return Stage12Config(values=dict(values), main_url=main_url, failure_url=failure_url)


def default_approval_path() -> Path:
    home = os.environ.get("HOME", "")
    if not home:
        raise Stage12Error("HOME is not set; cannot locate approval file")
    return Path(home) / ".config" / "nms" / "stage12" / APPROVAL_NAME


def resolve_approval_path(explicit: str | None) -> Path:
    if explicit is None:
        return default_approval_path()
    path = Path(explicit)
    if not path.is_absolute():
        raise Stage12Error("approval-file path must be absolute")
    return path


def validate_approval_file(
    path: Path,
    *,
    now: datetime | None = None,
    euid: int | None = None,
) -> datetime:
    owner = os.geteuid() if euid is None else euid
    fd, st = _open_validated_regular(
        path,
        "runner-failure approval file",
        owner=owner,
        mode_policy=_approval_mode_policy,
    )
    try:
        data = _read_fd(fd, st, APPROVAL_MAX_BYTES, "runner-failure approval file")
    finally:
        os.close(fd)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Stage12Error("runner-failure approval file is not valid UTF-8") from exc
    if "\x00" in text or "\r" in text:
        raise Stage12Error("runner-failure approval file contains control characters")
    lines = text.splitlines()
    if len(lines) != 2:
        raise Stage12Error("runner-failure approval file must contain exactly two entries")
    entries: dict[str, str] = {}
    for line in lines:
        if not line or line != line.strip() or line.startswith("#") or "=" not in line:
            raise Stage12Error("runner-failure approval file is malformed")
        key, _, value = line.partition("=")
        if key not in ("database", "approved_at"):
            raise Stage12Error("runner-failure approval file has an unexpected key")
        if key in entries:
            raise Stage12Error("runner-failure approval file has a duplicate key")
        if not value:
            raise Stage12Error("runner-failure approval file has an empty value")
        entries[key] = value
    if set(entries) != {"database", "approved_at"}:
        raise Stage12Error("runner-failure approval file is incomplete")
    if entries["database"] != FAILURE_DB:
        raise Stage12Error(f"runner-failure approval must name {FAILURE_DB}")

    raw = entries["approved_at"]
    try:
        stamp = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    except ValueError as exc:
        raise Stage12Error("runner-failure approval timestamp is not ISO-8601") from exc
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise Stage12Error("runner-failure approval timestamp must be UTC")
    current = datetime.now(timezone.utc) if now is None else now
    if current.tzinfo is None or current.utcoffset() != timedelta(0):
        raise Stage12Error("approval comparison time must be UTC")
    if stamp - current > APPROVAL_FUTURE_SKEW:
        raise Stage12Error("runner-failure approval timestamp is too far in the future")
    if current - stamp > APPROVAL_MAX_AGE:
        raise Stage12Error("runner-failure approval timestamp is older than 24 hours")
    return stamp


def resolve_manifest_test(name: str, tests_dir: Path) -> Path:
    if not name or name != name.strip():
        raise Stage12Error("manifest test path is malformed")
    if "/" in name or "\\" in name or name in {".", ".."}:
        raise Stage12Error("manifest test path must be a flat filename")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.py", name):
        raise Stage12Error("manifest test path must be a Python filename")
    base = tests_dir.resolve()
    candidate = tests_dir / name
    try:
        lst = os.lstat(candidate)
    except OSError as exc:
        raise Stage12Error(f"manifest test is missing: {name}") from exc
    if stat.S_ISLNK(lst.st_mode):
        raise Stage12Error(f"manifest test must not be a symlink: {name}")
    if not stat.S_ISREG(lst.st_mode):
        raise Stage12Error(f"manifest test is not a regular file: {name}")
    if candidate.resolve().parent != base:
        raise Stage12Error("manifest test escapes the tests directory")
    return candidate


def parse_manifest(path: Path, tests_dir: Path) -> list[str]:
    try:
        data, _ = _read_regular_nofollow(path, ENV_MAX_BYTES)
        text = data.decode("utf-8")
    except Stage12Error:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise Stage12Error("test manifest is missing or invalid") from exc
    if "\x00" in text or "\r" in text:
        raise Stage12Error("test manifest contains control characters")
    entries: list[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line in seen:
            raise Stage12Error(f"duplicate test manifest entry: {line}")
        resolve_manifest_test(line, tests_dir)
        seen.add(line)
        entries.append(line)
    if not entries:
        raise Stage12Error("test manifest contains no tests; refusing an empty run")
    return entries


def build_child_env(
    base: dict[str, str],
    mode: str,
    config: Stage12Config,
    approval_file: Path | None = None,
) -> dict[str, str]:
    if mode not in VALID_MODES:
        raise Stage12Error(f"invalid mode: {mode}")
    child = {key: base[key] for key in BASE_ENV_KEYS if key in base}
    if mode == "rerun":
        child["DATABASE_URL"] = config.values["DATABASE_URL"]
    else:
        child["DATABASE_URL"] = config.values["STAGE12_RUNNER_FAILURE_DATABASE_URL"]
        if child["DATABASE_URL"] == config.values["DATABASE_URL"]:
            raise Stage12Error("runner-failure child would receive the main database")
    child["STAGE12_GUARD_MODE"] = mode
    if approval_file is not None:
        if mode != "runner-failure":
            raise Stage12Error("approval file is only valid for runner-failure mode")
        child["STAGE12_APPROVAL_FILE"] = str(approval_file)
    else:
        child.pop("STAGE12_APPROVAL_FILE", None)
    child.pop("STAGE12_MAIN_DATABASE_URL", None)
    for key in list(child):
        if key.startswith("PG") or key.startswith("POSTGRES_") or key.startswith("DOCKER_"):
            child.pop(key, None)
    return child


def validate_compose_file(path: Path) -> None:
    try:
        import safe_input
    except ImportError as exc:
        raise Stage12Error("safe input helper is required for Compose validation") from exc
    try:
        raw = safe_input.safe_read_compose(path)
        doc = safe_input.load_compose_yaml(raw)
    except safe_input.SafeInputError as exc:
        raise Stage12Error(str(exc)) from exc
    if not isinstance(doc, dict):
        raise Stage12Error("compose file must be a mapping")
    unexpected_top = sorted(set(doc) - COMPOSE_TOP_LEVEL_KEYS)
    if unexpected_top:
        raise Stage12Error(f"compose top-level key is not allowed: {unexpected_top[0]}")
    if doc.get("name") != EXPECTED_PROJECT:
        raise Stage12Error("compose project name mismatch")
    services = doc.get("services")
    if not isinstance(services, dict) or set(services) != {EXPECTED_SERVICE}:
        raise Stage12Error("compose service set mismatch")
    service = services[EXPECTED_SERVICE]
    if not isinstance(service, dict):
        raise Stage12Error("compose service definition is malformed")
    unexpected_service = sorted(set(service) - COMPOSE_SERVICE_KEYS)
    if unexpected_service:
        raise Stage12Error(
            f"compose service key is not allowed: {unexpected_service[0]}"
        )
    if service.get("image") != EXPECTED_IMAGE:
        raise Stage12Error("compose image mismatch")
    if service.get("container_name") != EXPECTED_CONTAINER:
        raise Stage12Error("compose container_name mismatch")
    if service.get("restart") != COMPOSE_RESTART:
        raise Stage12Error("compose restart policy must be 'no'")

    labels = service.get("labels")
    if not isinstance(labels, dict) or set(labels) != COMPOSE_LABEL_KEYS:
        raise Stage12Error("compose service labels are missing or unexpected")
    if labels["com.docker.compose.project"] != EXPECTED_PROJECT:
        raise Stage12Error("compose project label mismatch")
    if labels["com.docker.compose.service"] != EXPECTED_SERVICE:
        raise Stage12Error("compose service label mismatch")

    environment = service.get("environment")
    if not isinstance(environment, dict) or set(environment) != COMPOSE_ENVIRONMENT_KEYS:
        raise Stage12Error("compose environment keys are missing or unexpected")
    required = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")
    for key in required:
        value = environment[key]
        if not isinstance(value, str) or "${" not in value:
            raise Stage12Error(f"compose {key} must reference an env-file value")
        if ":-" in value:
            raise Stage12Error(f"compose {key} must not have a fallback")
        if ":?" not in value:
            raise Stage12Error(f"compose {key} must be required")
    if environment["TIMESCALEDB_TELEMETRY"] != "off":
        raise Stage12Error("compose Timescale telemetry must be off")

    ports = service.get("ports")
    if ports != COMPOSE_PUBLISHED_PORTS:
        raise Stage12Error("compose must publish exactly 127.0.0.1:55436:5432")
    volumes = service.get("volumes")
    if volumes != COMPOSE_DATA_VOLUMES:
        raise Stage12Error("compose data volume mapping mismatch")
    if service.get("tmpfs") != COMPOSE_TMPFS:
        raise Stage12Error("compose tmpfs mapping mismatch")

    healthcheck = service.get("healthcheck")
    if not isinstance(healthcheck, dict) or set(healthcheck) != COMPOSE_HEALTHCHECK_KEYS:
        raise Stage12Error("compose healthcheck is missing or unexpected")
    for key, expected in COMPOSE_HEALTHCHECK_VALUES.items():
        if healthcheck.get(key) != expected:
            raise Stage12Error(f"compose healthcheck {key} must be {expected!r}")
    test = healthcheck.get("test")
    if not isinstance(test, list) or len(test) != 2 or test[0] != "CMD-SHELL":
        raise Stage12Error("compose healthcheck test is malformed")
    command = test[1]
    if not isinstance(command, str):
        raise Stage12Error("compose healthcheck command is malformed")
    if "$${POSTGRES_USER" not in command or "$${POSTGRES_DB" not in command:
        raise Stage12Error("compose healthcheck must use required POSTGRES identity")
    if ":-" in command:
        raise Stage12Error("compose healthcheck must not use fallback values")

    top_volumes = doc.get("volumes")
    if not isinstance(top_volumes, dict) or set(top_volumes) != {"pgdata-stage12-test"}:
        raise Stage12Error("compose volume set mismatch")
    volume = top_volumes["pgdata-stage12-test"]
    if not isinstance(volume, dict) or set(volume) != COMPOSE_VOLUME_KEYS:
        raise Stage12Error("compose volume definition is missing or unexpected")
    if volume.get("name") != EXPECTED_VOLUME:
        raise Stage12Error("compose volume name mismatch")
    volume_labels = volume.get("labels")
    if not isinstance(volume_labels, dict) or set(volume_labels) != COMPOSE_VOLUME_LABEL_KEYS:
        raise Stage12Error("compose volume labels are missing or unexpected")
    if volume_labels["com.docker.compose.project"] != EXPECTED_PROJECT:
        raise Stage12Error("compose volume project label mismatch")
    if volume_labels["com.docker.compose.volume"] != EXPECTED_VOLUME_LABEL:
        raise Stage12Error("compose volume label mismatch")


def _usage() -> str:
    return (
        "usage:\n"
        "  stage12_env.py --validate-env PATH\n"
        "  stage12_env.py --check-approval [ABSOLUTE_PATH]\n"
        "  stage12_env.py --validate-compose PATH\n"
        "  stage12_env.py --check-live-db EXPECTED_DB\n"
    )


def check_live_db(expected_db: str) -> str:
    """Read-only live identity check used by the preflight --phase full gate."""
    if expected_db not in LIVE_DB_TARGETS:
        raise Stage12Error("live database check target is not approved")
    try:
        import psycopg
    except ImportError as exc:
        raise Stage12Error("psycopg is required for the live database check") from exc
    if os.environ.get("PGHOSTADDR"):
        raise Stage12Error("live database check refuses an inherited PGHOSTADDR")
    host = os.environ.get("PGHOST", "")
    port = os.environ.get("PGPORT", "")
    dbname = os.environ.get("PGDATABASE", "")
    user = os.environ.get("PGUSER", "")
    password = os.environ.get("PGPASSWORD", "")
    passfile = os.environ.get("PGPASSFILE", "")
    if host not in ALLOWED_HOSTS:
        raise Stage12Error("live database check host is not approved")
    if port != EXPECTED_PORT:
        raise Stage12Error(f"live database check port must be {EXPECTED_PORT}")
    if dbname != expected_db:
        raise Stage12Error("live database check database does not match the expected target")
    if not user:
        raise Stage12Error("live database check credentials are missing")
    if passfile:
        validate_passfile(Path(passfile))
        os.environ.pop("PGPASSWORD", None)
    elif not password:
        raise Stage12Error("live database check credentials are missing")
    try:
        timeout = int(os.environ.get("PGCONNECT_TIMEOUT", "5"))
    except ValueError as exc:
        raise Stage12Error("live database check timeout is invalid") from exc
    if timeout < 1 or timeout > 30:
        raise Stage12Error("live database check timeout is out of range")

    connect_args = {
        "host": host,
        "port": int(port),
        "dbname": dbname,
        "user": user,
        "connect_timeout": timeout,
        "options": (
            "-c default_transaction_read_only=on "
            "-c statement_timeout=5000 "
            "-c lock_timeout=5000"
        ),
    }
    if passfile:
        connect_args["passfile"] = passfile
    else:
        connect_args["password"] = password

    row: tuple | None = None
    try:
        with psycopg.connect(**connect_args) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT current_database() || '|' || inet_server_port()::text"
                )
                row = cur.fetchone()
            conn.rollback()
    except Stage12Error:
        raise
    except Exception:
        raise Stage12Error("live database connection check failed") from None

    if not row or len(row) != 1 or not isinstance(row[0], str):
        raise Stage12Error("live database identity result is malformed")
    ident = row[0]
    current_db, _, port_text = ident.partition("|")
    if current_db != expected_db:
        raise Stage12Error("live database current_database() mismatch")
    if not port_text.isdigit():
        raise Stage12Error("live database server port is invalid")
    return ident


def main(argv: list[str]) -> int:
    try:
        if argv and argv[0] == "--validate-env":
            if len(argv) != 2:
                raise Stage12Error("--validate-env requires exactly one path")
            validate_env_values(load_env_file(Path(argv[1])))
            print("stage12-env: env OK")
            return 0
        if argv and argv[0] == "--check-approval":
            if len(argv) > 2:
                raise Stage12Error("--check-approval accepts at most one path")
            path = resolve_approval_path(argv[1] if len(argv) == 2 else None)
            validate_approval_file(path)
            print("stage12-env: approval OK")
            return 0
        if argv and argv[0] == "--validate-compose":
            if len(argv) != 2:
                raise Stage12Error("--validate-compose requires exactly one path")
            validate_compose_file(Path(argv[1]))
            print("stage12-env: compose OK")
            return 0
        if argv and argv[0] == "--check-live-db":
            if len(argv) != 2:
                raise Stage12Error("--check-live-db requires exactly one database name")
            print(check_live_db(argv[1]))
            return 0
        raise Stage12Error("unknown or missing command")
    except Stage12Error as exc:
        print(f"stage12-env: refused: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("stage12-env: refused: internal validation error", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
