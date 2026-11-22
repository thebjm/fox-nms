#!/usr/bin/env python3
"""Fail-closed environment helpers for the isolated nms-s12gate2 probe."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
COMPOSE_FILE = ROOT / "docker-compose.s12gate2.yml"
APPROVAL_FILE = ROOT / "docs" / "STAGE_12_VERIFICATION_EVIDENCE.md"
DEFAULT_ENV_FILE = ROOT / ".env.s12gate2"
MIGRATIONS_DIR = ROOT / "db" / "migrations"
APPROVED_PSQL_WRAPPER = ROOT / "db" / "scripts" / "s12gate2-psql-docker.sh"
# Updated only together with the reviewed wrapper. This binds PSQL_CMD to one
# executable and detects accidental or unauthorized replacement.
APPROVED_PSQL_WRAPPER_SHA256 = "ca597f206f246addfeddc15c308ee129246b57122f1e6e6024424878df916302"
# Single-use consumption ledger for the probe-only approval. The ledger records
# that an attempt consumed the approval; it never authorizes a new attempt and
# is never reset automatically. Owner review is required for any reset.
APPROVAL_LEDGER_PATH = ROOT / ".s12gate2-approval-ledger.jsonl"
APPROVAL_LEDGER_LOCK_PATH = ROOT / ".s12gate2-approval-ledger.lock"
APPROVAL_MAX_AGE = timedelta(hours=24)
APPROVAL_FUTURE_SKEW = timedelta(minutes=5)
APPROVAL_LEDGER_MAX_BYTES = 262144
# A captured approval timestamp is a single, strictly parsed UTC instant.
APPROVAL_STAMP_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
)
MIGRATION_NAMES = (
    "01_extensions_roles.sql",
    "02_base.sql",
    "03_inventory.sql",
    "04_credentials.sql",
    "05_jobs_registry.sql",
    "06_hypertables.sql",
    "07_events_alerts.sql",
    "08_discovery_topo.sql",
    "09_users_security.sql",
    "10_ops.sql",
    "11_rls.sql",
    "12_aggregates.sql",
)
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
PYTHON_OVERRIDE_KEYS = (
    "PYTHON",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "PYTHONINSPECT",
    "PYTHONUSERBASE",
    "PYTHONSAFEPATH",
)

PROJECT = "nms-s12gate2"
SERVICE = "db-s12gate2"
CONTAINER = "nms-db-s12gate2"
VOLUME = "nms-pgdata-s12gate2"
VOLUME_LABEL = "pgdata-s12gate2"
NETWORK = "nms-s12gate2_default"
NETWORK_LABEL = "s12gate2"
DATABASE = "nms_s12gate2"
DB_USER = "nms_s12gate2"
PORT = 55437
IMAGE = "timescale/timescaledb:2.15.3-pg16"
HOST = "127.0.0.1"
APPROVAL_REF = "LOCAL-G2-RPROV01-001"
BASELINE = "7f8201b"
PASSWORD_PLACEHOLDER = "s12gate2-test-only-change-me"
PASSWORD_RE = re.compile(r"^[A-Za-z0-9._~!^&*+=-]{16,}$")
ENV_MAX_BYTES = 16384

ENV_KEYS = (
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "S12GATE2_POSTGRES_PORT",
    "S12GATE2_EXPECTED_DB",
    "S12GATE2_EXPECTED_PORT",
    "S12GATE2_EXPECTED_PROJECT",
    "S12GATE2_EXPECTED_SERVICE",
    "S12GATE2_EXPECTED_CONTAINER",
    "S12GATE2_EXPECTED_VOLUME",
    "S12GATE2_EXPECTED_VOLUME_LABEL",
    "S12GATE2_EXPECTED_NETWORK",
    "S12GATE2_EXPECTED_IMAGE",
    "DATABASE_URL",
)

COMPOSE_TOP_KEYS = {"name", "services", "volumes", "networks"}
COMPOSE_SERVICE_KEYS = {
    "image",
    "container_name",
    "restart",
    "labels",
    "environment",
    "ports",
    "volumes",
    "networks",
    "healthcheck",
    "tmpfs",
}
COMPOSE_ENVIRONMENT_KEYS = {
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "TIMESCALEDB_TELEMETRY",
}
COMPOSE_HEALTHCHECK_KEYS = {
    "test",
    "interval",
    "timeout",
    "retries",
    "start_period",
}
COMPOSE_VOLUME_KEYS = {"name", "labels"}
COMPOSE_NETWORK_KEYS = {"name", "labels"}


class S12Gate2Error(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    env_file: Path
    values: dict[str, str]
    database_url: str
    password: str


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise S12Gate2Error(f"duplicate YAML key: {key}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)


def _require(condition, message):
    if not condition:
        raise S12Gate2Error(message)


def _open_regular(path, mode):
    path = Path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise S12Gate2Error(f"cannot open {path}: {exc.strerror}") from exc
    try:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode), f"{path} is not a regular file")
        _require(info.st_size <= ENV_MAX_BYTES, f"{path} is too large")
        if mode is not None:
            _require(stat.S_IMODE(info.st_mode) & 0o077 == 0, f"{path} mode is not 0600 or stricter")
            _require(info.st_uid == mode, f"{path} owner is not the effective user")
        with os.fdopen(fd, "r", encoding="utf-8", newline="") as handle:
            fd = -1
            return handle.read()
    finally:
        if fd >= 0:
            os.close(fd)


def load_env_file(path=None, euid=None):
    path = Path(path or DEFAULT_ENV_FILE)
    text = _open_regular(path, os.geteuid() if euid is None else euid)
    _require("\x00" not in text, "environment file contains NUL")
    _require("\r" not in text, "environment file contains CR")
    return parse_env_text(text)


def parse_env_text(text):
    _require(isinstance(text, str), "environment text must be a string")
    _require("\x00" not in text, "environment text contains NUL")
    _require("\r" not in text, "environment text contains CR")
    values = {}
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        _require(not line.startswith("export "), f"line {line_number}: export is not allowed")
        match = re.fullmatch(r"([A-Z][A-Z0-9_]*)=([^\n]*)", line)
        _require(match is not None, f"line {line_number}: malformed assignment")
        key, value = match.group(1), match.group(2)
        _require(key not in values, f"line {line_number}: duplicate key {key}")
        _require(value != "", f"line {line_number}: empty value for {key}")
        values[key] = value
    _require(set(values) == set(ENV_KEYS), "environment key set mismatch")
    return values


def validate_env_values(values, allow_placeholder=False):
    _require(set(values) == set(ENV_KEYS), "environment key set mismatch")
    expected = {
        "POSTGRES_USER": DB_USER,
        "POSTGRES_DB": DATABASE,
        "S12GATE2_POSTGRES_PORT": str(PORT),
        "S12GATE2_EXPECTED_DB": DATABASE,
        "S12GATE2_EXPECTED_PORT": str(PORT),
        "S12GATE2_EXPECTED_PROJECT": PROJECT,
        "S12GATE2_EXPECTED_SERVICE": SERVICE,
        "S12GATE2_EXPECTED_CONTAINER": CONTAINER,
        "S12GATE2_EXPECTED_VOLUME": VOLUME,
        "S12GATE2_EXPECTED_VOLUME_LABEL": VOLUME_LABEL,
        "S12GATE2_EXPECTED_NETWORK": NETWORK,
        "S12GATE2_EXPECTED_IMAGE": IMAGE,
    }
    for key, wanted in expected.items():
        _require(values[key] == wanted, f"{key} must be {wanted}")

    password = values["POSTGRES_PASSWORD"]
    _require(PASSWORD_RE.fullmatch(password) is not None, "POSTGRES_PASSWORD must be 16+ safe characters")
    if not allow_placeholder:
        _require(password != PASSWORD_PLACEHOLDER, "POSTGRES_PASSWORD still uses the placeholder")
        _require("change-me" not in password, "POSTGRES_PASSWORD must not contain change-me")

    url = values["DATABASE_URL"]
    _require("\n" not in url and "\r" not in url and " " not in url, "DATABASE_URL contains whitespace")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise S12Gate2Error("DATABASE_URL is malformed") from exc
    _require(parsed.scheme == "postgresql", "DATABASE_URL scheme must be postgresql")
    _require(parsed.hostname == HOST, f"DATABASE_URL host must be {HOST}")
    _require(port == PORT, f"DATABASE_URL port must be {PORT}")
    _require(parsed.path == f"/{DATABASE}", f"DATABASE_URL database must be {DATABASE}")
    _require(parsed.query == "" and parsed.fragment == "", "DATABASE_URL must not contain query or fragment")
    _require(parsed.username == DB_USER, f"DATABASE_URL user must be {DB_USER}")
    _require(unquote(parsed.password or "") == password, "DATABASE_URL password does not match POSTGRES_PASSWORD")
    _require(parsed.geturl() == url, "DATABASE_URL contains unsupported encoding")

    return Config(
        env_file=Path(DEFAULT_ENV_FILE),
        values=dict(values),
        database_url=url,
        password=password,
    )


def load_config(path=None, allow_placeholder=False):
    validate_runtime_overrides()
    path = Path(path or DEFAULT_ENV_FILE)
    config = validate_env_values(load_env_file(path), allow_placeholder=allow_placeholder)
    return Config(
        env_file=path,
        values=config.values,
        database_url=config.database_url,
        password=config.password,
    )


def _compose_mapping(value, label):
    _require(isinstance(value, dict), f"{label} must be a mapping")
    return value


def validate_compose_file(path=None):
    path = Path(path or COMPOSE_FILE)
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except (OSError, yaml.YAMLError) as exc:
        raise S12Gate2Error(f"cannot read Compose file: {exc}") from exc
    data = _compose_mapping(data, "Compose file")
    _require(set(data) == COMPOSE_TOP_KEYS, "Compose top-level key set mismatch")
    _require(data["name"] == PROJECT, f"Compose project must be {PROJECT}")

    services = _compose_mapping(data["services"], "services")
    _require(set(services) == {SERVICE}, f"Compose service must be {SERVICE}")
    service = _compose_mapping(services[SERVICE], "service")
    _require(set(service) == COMPOSE_SERVICE_KEYS, "Compose service key set mismatch")
    _require(service["image"] == IMAGE, f"Compose image must be {IMAGE}")
    _require(service["container_name"] == CONTAINER, f"Compose container must be {CONTAINER}")
    _require(service["restart"] == "no", "Compose restart must be no")
    _require(
        service["labels"] == {
            "com.docker.compose.project": PROJECT,
            "com.docker.compose.service": SERVICE,
        },
        "Compose service labels mismatch",
    )

    environment = _compose_mapping(service["environment"], "environment")
    _require(set(environment) == COMPOSE_ENVIRONMENT_KEYS, "Compose environment key set mismatch")
    _require(environment["POSTGRES_USER"] == "${POSTGRES_USER:?set POSTGRES_USER}", "Compose user interpolation mismatch")
    _require(
        environment["POSTGRES_PASSWORD"]
        == "${POSTGRES_PASSWORD:?set a unique non-placeholder POSTGRES_PASSWORD}",
        "Compose password interpolation mismatch",
    )
    _require(environment["POSTGRES_DB"] == "${POSTGRES_DB:?set POSTGRES_DB}", "Compose database interpolation mismatch")
    _require(environment["TIMESCALEDB_TELEMETRY"] == "off", "Compose telemetry must be off")

    _require(service["ports"] == [f"{HOST}:{PORT}:5432"], "Compose port mapping mismatch")
    _require(service["volumes"] == [f"{VOLUME_LABEL}:/var/lib/postgresql/data"], "Compose volume mount mismatch")
    _require(service["networks"] == [NETWORK_LABEL], "Compose network attachment mismatch")
    _require(service["tmpfs"] == ["/tmp"], "Compose tmpfs mismatch")

    healthcheck = _compose_mapping(service["healthcheck"], "healthcheck")
    _require(set(healthcheck) == COMPOSE_HEALTHCHECK_KEYS, "Compose healthcheck key set mismatch")
    _require(
        healthcheck["test"]
        == [
            "CMD-SHELL",
            'pg_isready -U "$${POSTGRES_USER:?set POSTGRES_USER}" -d "$${POSTGRES_DB:?set POSTGRES_DB}"',
        ],
        "Compose healthcheck command mismatch",
    )
    _require(healthcheck["interval"] == "5s", "Compose healthcheck interval mismatch")
    _require(healthcheck["timeout"] == "5s", "Compose healthcheck timeout mismatch")
    _require(healthcheck["retries"] == 20, "Compose healthcheck retries mismatch")
    _require(healthcheck["start_period"] == "10s", "Compose healthcheck start period mismatch")

    volumes = _compose_mapping(data["volumes"], "volumes")
    _require(set(volumes) == {VOLUME_LABEL}, f"Compose volume must be {VOLUME_LABEL}")
    volume = _compose_mapping(volumes[VOLUME_LABEL], "volume")
    _require(set(volume) == COMPOSE_VOLUME_KEYS, "Compose volume key set mismatch")
    _require(volume["name"] == VOLUME, f"Compose volume name must be {VOLUME}")
    _require(
        volume["labels"] == {
            "com.docker.compose.project": PROJECT,
            "com.docker.compose.volume": VOLUME_LABEL,
        },
        "Compose volume labels mismatch",
    )

    networks = _compose_mapping(data["networks"], "networks")
    _require(set(networks) == {NETWORK_LABEL}, f"Compose network must be {NETWORK_LABEL}")
    network = _compose_mapping(networks[NETWORK_LABEL], "network")
    _require(set(network) == COMPOSE_NETWORK_KEYS, "Compose network key set mismatch")
    _require(network["name"] == NETWORK, f"Compose network name must be {NETWORK}")
    _require(
        network["labels"] == {
            "com.docker.compose.project": PROJECT,
            "com.docker.compose.network": NETWORK_LABEL,
        },
        "Compose network labels mismatch",
    )
    return True


def validate_runtime_overrides():
    for key in PYTHON_OVERRIDE_KEYS:
        _require(key not in os.environ, f"inherited environment override is not allowed: {key}")
    path = os.environ.get("PATH", "")
    _require(path != "", "PATH is not set")
    for component in path.split(os.pathsep):
        _require(component != "" and os.path.isabs(component), "PATH contains an empty or relative component")
        try:
            info = os.stat(component)
        except OSError as exc:
            raise S12Gate2Error(f"cannot inspect PATH component {component}: {exc.strerror}") from exc
        _require(stat.S_ISDIR(info.st_mode), f"PATH component is not a directory: {component}")
        _require(info.st_mode & 0o022 == 0, f"PATH component is group/world writable: {component}")


def resolve_psql_cmd(value=None):
    value = os.environ.get("PSQL_CMD", "") if value is None else value
    _require(isinstance(value, str) and value != "", "PSQL_CMD must be set to the approved absolute wrapper")
    _require(value == value.strip(), "PSQL_CMD must not contain surrounding whitespace")
    _require(os.path.isabs(value), "PSQL_CMD must be an absolute path")
    candidate = Path(value)
    _require(candidate == APPROVED_PSQL_WRAPPER, "PSQL_CMD is not the approved gate2 wrapper")
    try:
        info = os.lstat(candidate)
    except OSError as exc:
        raise S12Gate2Error(f"PSQL_CMD does not exist: {value}") from exc
    _require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode), "approved wrapper is not a regular file")
    _require(info.st_uid == os.geteuid(), "approved wrapper owner is not the effective user")
    _require(info.st_mode & 0o022 == 0, "approved wrapper is group/world writable")
    _require(info.st_mode & stat.S_IXUSR != 0, "approved wrapper is not executable by its owner")
    try:
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
    except OSError as exc:
        raise S12Gate2Error(f"cannot hash approved wrapper: {exc.strerror}") from exc
    _require(
        digest == APPROVED_PSQL_WRAPPER_SHA256,
        "approved wrapper integrity check failed; review and update the approved hash",
    )
    return str(candidate)


def expected_migration_checksums():
    expected = {}
    for name in MIGRATION_NAMES:
        path = MIGRATIONS_DIR / name
        try:
            info = os.lstat(path)
        except OSError as exc:
            raise S12Gate2Error(f"migration is missing: {name}") from exc
        _require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode), f"migration is not a regular file: {name}")
        _require(info.st_uid == os.geteuid(), f"migration owner mismatch: {name}")
        _require(info.st_mode & 0o002 == 0, f"migration is world writable: {name}")
        try:
            expected[name.removesuffix(".sql")] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise S12Gate2Error(f"cannot hash migration {name}: {exc.strerror}") from exc
    return expected


def clean_env():
    env = {}
    for key, value in os.environ.items():
        if key.startswith(("PG", "PSQL", "DATABASE_URL", "S12GATE2_", "COMPOSE_", "DOCKER_", "PYTHON")):
            continue
        env[key] = value
    env["PATH"] = SAFE_PATH
    return env


def libpq_env(passfile):
    env = clean_env()
    env.update(
        {
            "PGHOST": HOST,
            "PGPORT": str(PORT),
            "PGUSER": DB_USER,
            "PGDATABASE": DATABASE,
            "PGPASSFILE": str(Path(passfile).resolve()),
            "PGSSLMODE": "disable",
            "PGCONNECT_TIMEOUT": "5",
        }
    )
    return env


def write_passfile(path, password):
    _require(PASSWORD_RE.fullmatch(password) is not None, "refusing unsafe password for passfile")
    path = Path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise S12Gate2Error(f"cannot create passfile: {exc.strerror}") from exc
    try:
        os.fchmod(fd, 0o600)
        line = f"{HOST}:{PORT}:{DATABASE}:{DB_USER}:{password}\n"
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    info = os.stat(path, follow_symlinks=False)
    _require(stat.S_ISREG(info.st_mode), "passfile is not a regular file")
    _require(stat.S_IMODE(info.st_mode) == 0o600, "passfile mode is not 0600")
    _require(info.st_uid == os.geteuid(), "passfile owner mismatch")


def remove_passfile(path):
    path = Path(path)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    _require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode), "refusing to remove non-regular passfile")
    os.unlink(path)


def _utc_now():
    return datetime.now(timezone.utc)


def validate_approval_record(path=None, require_timestamp=True):
    """Validate the approval record CONTENT and SCOPE.

    This function never applies the validity window: freshness is a separate
    concern enforced by :func:`validate_approval_freshness`, so an expired
    approval cannot block a safe teardown capture. It deliberately carries no
    clock parameter; there is no way to widen or narrow the window from here.
    """
    path = Path(path or APPROVAL_FILE)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise S12Gate2Error(f"cannot read approval record: {exc}") from exc
    for token in (
        APPROVAL_REF,
        "nms-s12gate2",
        "R-PROV-01",
        "single-use",
        "Bhaskar J Mudoi",
        "Owner",
        "Not authorized:",
        "production migration-12 retry",
    ):
        _require(token in text, f"approval record lacks {token}")
    matches = re.findall(r"(?m)^- UTC approval timestamp:\s*(.+?)\s*$", text)
    _require(
        len(matches) == 1,
        "approval record must contain exactly one UTC approval timestamp field",
    )
    raw = matches[0].replace("*", "").strip()
    if raw.upper().startswith("REQUIRES CAPTURE"):
        if require_timestamp:
            raise S12Gate2Error("approval UTC timestamp is not captured")
        return None
    _require(
        APPROVAL_STAMP_RE.fullmatch(raw) is not None,
        "approval UTC timestamp is malformed",
    )
    try:
        stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise S12Gate2Error("approval UTC timestamp is malformed") from exc
    _require(stamp.tzinfo is not None, "approval UTC timestamp lacks timezone")
    _require(stamp.utcoffset().total_seconds() == 0, "approval timestamp is not UTC")
    _require(
        "probe creation remains blocked" not in text,
        "approval status still says probe creation is blocked",
    )
    return stamp


def validate_approval_freshness(stamp, reference=None):
    """Enforce the single-use validity window for starting work.

    Called when an environment is initialized or a probe attempt begins. It is
    deliberately NOT called for teardown capture, so an expired approval does
    not strand a disposable target. The optional ``reference`` exists only so
    the window can be regression-tested; production callers pass nothing.
    """
    _require(isinstance(stamp, datetime), "approval timestamp is missing")
    _require(stamp.tzinfo is not None, "approval timestamp lacks timezone")
    _require(stamp.utcoffset().total_seconds() == 0, "approval timestamp is not UTC")
    now = _utc_now() if reference is None else reference
    _require(
        isinstance(now, datetime) and now.tzinfo is not None,
        "freshness reference lacks timezone",
    )
    _require(
        stamp <= now + APPROVAL_FUTURE_SKEW,
        "approval UTC timestamp is too far in the future",
    )
    _require(
        now - stamp <= APPROVAL_MAX_AGE,
        "approval UTC timestamp is older than the single-use validity window",
    )
    return stamp


def _open_ledger_lock(path):
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise S12Gate2Error(f"cannot open approval ledger lock: {exc.strerror}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise S12Gate2Error("approval ledger lock is not a regular file")
        if info.st_uid != os.geteuid():
            raise S12Gate2Error("approval ledger lock owner mismatch")
        if info.st_mode & 0o077:
            raise S12Gate2Error("approval ledger lock mode is too broad")
    except OSError as exc:
        os.close(fd)
        raise S12Gate2Error(f"cannot validate approval ledger lock: {exc.strerror}") from exc
    except BaseException:
        # Every refusal closes the descriptor it opened.
        os.close(fd)
        raise
    return fd


def _read_ledger_text(path):
    """Read the ledger through one O_NOFOLLOW descriptor and validate it.

    The descriptor is opened once and validated with fstat on that same
    descriptor, so the content can never be swapped between a stat call and
    the read. Returns None when the ledger does not exist yet.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise S12Gate2Error(f"cannot open the approval ledger: {exc.strerror}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise S12Gate2Error("approval ledger is not a regular file")
        if info.st_uid != os.geteuid():
            raise S12Gate2Error("approval ledger owner mismatch")
        if info.st_mode & 0o077:
            raise S12Gate2Error("approval ledger mode is too broad")
        if info.st_size > APPROVAL_LEDGER_MAX_BYTES:
            raise S12Gate2Error("approval ledger is too large")
        with os.fdopen(fd, "r", encoding="utf-8", newline="") as handle:
            fd = -1
            return handle.read()
    except (OSError, UnicodeError) as exc:
        raise S12Gate2Error("approval ledger is unreadable; owner review required") from exc
    finally:
        if fd >= 0:
            os.close(fd)


def read_approval_ledger(path=None):
    """Return the parsed approval ledger events, failing closed on ambiguity."""
    path = Path(path or APPROVAL_LEDGER_PATH)
    text = _read_ledger_text(path)
    if text is None:
        return []
    events = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise S12Gate2Error(
                f"approval ledger line {number} is malformed; owner review required"
            ) from exc
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            raise S12Gate2Error(
                f"approval ledger line {number} is ambiguous; owner review required"
            )
        events.append(event)
    return events


def _fsync_parent_directory(path):
    """Make the ledger's directory entry durable.

    A failure is fatal: the caller must not report a consumption as durable
    when the directory entry was not synced.
    """
    directory = Path(path).parent
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        fd = os.open(directory, flags)
    except OSError as exc:
        raise S12Gate2Error(
            f"cannot open the approval ledger directory for durability: {exc.strerror}"
        ) from exc
    try:
        os.fsync(fd)
    except OSError as exc:
        raise S12Gate2Error(
            f"cannot durably record the approval ledger entry: {exc.strerror}"
        ) from exc
    finally:
        os.close(fd)


def _write_ledger_event(event, path=None):
    """Append one event to the ledger. The caller must hold the ledger lock.

    The entry is only reported as recorded after the file and its parent
    directory have been fsynced. A durability failure raises, and the caller
    must then treat the approval as consumed: the entry may already be on
    disk, so it is never safe to assume the approval is still available.
    """
    path = Path(path or APPROVAL_LEDGER_PATH)
    payload = (json.dumps(event, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise S12Gate2Error(f"cannot open approval ledger: {exc.strerror}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise S12Gate2Error("approval ledger is not a regular file")
        if info.st_uid != os.geteuid():
            raise S12Gate2Error("approval ledger owner mismatch")
        if info.st_mode & 0o077:
            raise S12Gate2Error("approval ledger mode is too broad")
        os.write(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    _fsync_parent_directory(path)


def assert_approval_unconsumed(reference=None, path=None):
    """Refuse when the single-use approval was already consumed."""
    reference = reference or APPROVAL_REF
    for event in read_approval_ledger(path):
        if event.get("event") == "approval_consumed" and event.get("reference") == reference:
            raise S12Gate2Error(
                "approval was already consumed by an earlier attempt; owner review of "
                f"{APPROVAL_LEDGER_PATH.name} is required and tooling performs no reset"
            )
    return True


def consume_approval(reference=None, approval_timestamp=None, attempt_id=None, path=None, lock_path=None):
    """Atomically consume the single-use approval; never resets the ledger."""
    reference = reference or APPROVAL_REF
    attempt_id = attempt_id or "unknown"
    lock_fd = _open_ledger_lock(Path(lock_path or APPROVAL_LEDGER_LOCK_PATH))
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        for event in read_approval_ledger(path):
            if event.get("event") == "approval_consumed" and event.get("reference") == reference:
                raise S12Gate2Error(
                    "approval was already consumed by an earlier attempt; owner review of "
                    f"{APPROVAL_LEDGER_PATH.name} is required and tooling performs no reset"
                )
        stamp = _utc_now().isoformat()
        event = {
            "event": "approval_consumed",
            "reference": reference,
            "approval_timestamp": approval_timestamp.isoformat()
            if isinstance(approval_timestamp, datetime)
            else str(approval_timestamp),
            "consumed_at": stamp,
            "attempt_id": attempt_id,
        }
        _write_ledger_event(event, path=path)
        return event
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def record_approval_event(event, attempt_id=None, path=None, lock_path=None):
    """Append a non-authorizing audit event (for example a P4 recovery notice)."""
    payload = dict(event)
    payload.setdefault("event", "audit")
    payload.setdefault("attempt_id", attempt_id or "unknown")
    payload.setdefault("recorded_at", _utc_now().isoformat())
    lock_fd = _open_ledger_lock(Path(lock_path or APPROVAL_LEDGER_LOCK_PATH))
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        _write_ledger_event(payload, path=path)
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)
    return payload


def _shell_exports(passfile):
    env = libpq_env(passfile)
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGDATABASE", "PGPASSFILE", "PGSSLMODE", "PGCONNECT_TIMEOUT"):
        print(f"export {key}={shlex.quote(env[key])}")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=str(DEFAULT_ENV_FILE))
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write-passfile")
    parser.add_argument("--print-psql-cmd", action="store_true")
    parser.add_argument("--libpq-shell", action="store_true")
    parser.add_argument("--passfile")
    parser.add_argument("--validate-approval", action="store_true")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.env_file)
        if args.check:
            validate_compose_file()
        if args.write_passfile:
            write_passfile(args.write_passfile, config.password)
        if args.libpq_shell:
            _require(args.passfile is not None, "--libpq-shell requires --passfile")
            _shell_exports(args.passfile)
        if args.print_psql_cmd:
            print(resolve_psql_cmd())
        if args.validate_approval:
            stamp = validate_approval_record()
            print(stamp.isoformat().replace("+00:00", "Z"))
    except S12Gate2Error as exc:
        print(f"s12gate2 env: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
