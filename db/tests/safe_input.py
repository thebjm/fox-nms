#!/usr/bin/env python3
"""Shared safe-input and Stage 11 Compose validation helpers.

Inputs are opened without following symlinks and without blocking on FIFOs.
Only regular, single-link, effective-user-owned files are accepted. The helper
copies validated inputs into a caller-owned 0700 directory so later consumers
do not re-open a replaceable repository path.

Compose validation is semantic. PyYAML is required; there is no regex fallback.
Duplicate keys, anchors, aliases, merge keys, unexpected keys, protected
resources, and unsafe settings are refused.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import sys
import urllib.parse
from pathlib import Path

try:
    import yaml
    from yaml.nodes import MappingNode, ScalarNode, SequenceNode
except ImportError:  # pragma: no cover - exercised by the explicit error path
    yaml = None
    MappingNode = ScalarNode = SequenceNode = ()

SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ENV_MAX_BYTES = 64 * 1024
COMPOSE_MAX_BYTES = 256 * 1024
ROOT = Path(__file__).resolve().parents[2]
APPROVED_PSQL_WRAPPER = ROOT / "db" / "scripts" / "psql-docker.sh"

PROTECTED_TOKENS = (
    "nms_test",
    "nms-db-test",
    "nms-pgdata-test",
    "docker-compose.db-test.yml",
    "55433",
    "nms_stage12_test",
    "nms_stage12_test_runner_fail",
    "nms_stage12_probe",
    "nms-db-stage12",
    "nms-db-stage12-probe",
    "nms-db-stage12-test",
    "nms-pgdata-stage12",
    "nms-pgdata-stage12-probe",
    "nms-pgdata-stage12-test",
    "nms-stage12-test",
    "nms-stage12-test_default",
    "nms-stage12-probe",
    "nms-stage12-probe_default",
    "docker-compose.stage12-test.yml",
    "55435",
    "55436",
    "nms-s12gate2",
    "nms-s12gate2_default",
    "nms-db-s12gate2",
    "nms-pgdata-s12gate2",
    "nms_s12gate2",
    "nms_s12gate2_default",
    "docker-compose.s12gate2.yml",
    "55437",
)

EXPECTED_PROJECT = "nms-stage11-test"
EXPECTED_SERVICE = "db-stage11"
EXPECTED_CONTAINER = "nms-db-stage11"
EXPECTED_VOLUME = "nms-pgdata-stage11"
EXPECTED_VOLUME_KEY = "pgdata-stage11"
EXPECTED_IMAGE = "timescale/timescaledb:2.15.3-pg16"
EXPECTED_USER = "nms"
EXPECTED_DB = "nms_stage11_test"
EXPECTED_HOST_PORT = "55434"
EXPECTED_PORT = "127.0.0.1:55434:5432"
EXPECTED_ENVIRONMENT = {
    "POSTGRES_USER": "${POSTGRES_USER:?set POSTGRES_USER}",
    "POSTGRES_PASSWORD": "${POSTGRES_PASSWORD:?set a unique non-placeholder POSTGRES_PASSWORD}",
    "POSTGRES_DB": "${POSTGRES_DB:?set POSTGRES_DB}",
    "TIMESCALEDB_TELEMETRY": "off",
}
EXPECTED_HEALTHCHECK = {
    "test": [
        "CMD-SHELL",
        'pg_isready -U "$${POSTGRES_USER:?set POSTGRES_USER}" -d "$${POSTGRES_DB:?set POSTGRES_DB}"',
    ],
    "interval": "5s",
    "timeout": "5s",
    "retries": 20,
    "start_period": "10s",
}
STAGE11_ENV_KEYS = (
    "DATABASE_URL",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "STAGE11_POSTGRES_PORT",
    "STAGE11_EXPECTED_DB",
    "STAGE11_EXPECTED_PORT",
)
STAGE11_PASSWORD_MIN_LENGTH = 16
STAGE11_PASSWORD_MAX_LENGTH = 128
STAGE11_PASSWORD_ALLOWED = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~-"
)
STAGE11_FORBIDDEN_PASSWORDS = frozenset(
    {"password", "postgres", "test", "nms", "stage11", "stage11-test"}
)
STAGE11_FORBIDDEN_PASSWORD_TOKENS = (
    "change-me",
    "change_me",
    "changeme",
    "placeholder",
    "example",
    "test-only",
    "test_only",
    "testonly",
)
EXPECTED_SERVICE_KEYS = frozenset(
    {
        "image",
        "container_name",
        "restart",
        "environment",
        "ports",
        "volumes",
        "healthcheck",
        "tmpfs",
    }
)
EXPECTED_TOP_LEVEL_KEYS = frozenset({"name", "services", "volumes"})


class SafeInputError(RuntimeError):
    """Raised when an input cannot be read, copied, or validated safely."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SafeInputError(message)


def _control_free(value: str, label: str) -> None:
    _require("\x00" not in value, f"{label} contains a NUL byte")
    _require("\r" not in value, f"{label} contains a carriage return")


def _no_control_chars(value: str, label: str) -> None:
    _require(
        not any(ord(char) < 32 or ord(char) == 127 for char in value),
        f"{label} contains a control character",
    )


def _safe_read(path: Path, label: str, max_bytes: int, secret: bool) -> bytes:
    nofollow = getattr(os, "O_NOFOLLOW", None)
    nonblock = getattr(os, "O_NONBLOCK", None)
    _require(nofollow is not None, "O_NOFOLLOW is unavailable")
    _require(nonblock is not None, "O_NONBLOCK is unavailable")
    flags = os.O_RDONLY | nofollow | nonblock | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise SafeInputError(f"{label} is missing or unsafe") from exc
    try:
        before = os.fstat(fd)
        _require(stat.S_ISREG(before.st_mode), f"{label} must be a regular file")
        _require(before.st_uid == os.geteuid(), f"{label} owner is not the effective user")
        _require(before.st_nlink == 1, f"{label} has an unsafe link count")
        mode = stat.S_IMODE(before.st_mode)
        if secret:
            _require((mode & 0o077) == 0, f"{label} permissions must be 0600 or stricter")
            _require((mode & 0o400) != 0, f"{label} must be readable by its owner")
        else:
            _require((mode & 0o002) == 0, f"{label} must not be other-writable")
        _require(before.st_size <= max_bytes, f"{label} is too large")
        chunks = []
        remaining = max_bytes + 1
        while remaining:
            chunk = os.read(fd, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        after = os.fstat(fd)
        _require(
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
            == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns),
            f"{label} changed while being read",
        )
    finally:
        os.close(fd)
    data = b"".join(chunks)
    _require(len(data) <= max_bytes, f"{label} is too large")
    try:
        path_stat = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise SafeInputError(f"{label} changed while being read") from exc
    _require(stat.S_ISREG(path_stat.st_mode), f"{label} changed while being read")
    _require(
        (path_stat.st_dev, path_stat.st_ino, path_stat.st_nlink)
        == (before.st_dev, before.st_ino, 1),
        f"{label} changed while being read",
    )
    _control_free(data.decode("utf-8", "strict"), label)
    return data


def safe_read_env(path: Path) -> str:
    data = _safe_read(Path(path), "env file", ENV_MAX_BYTES, secret=True)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SafeInputError("env file is not valid UTF-8") from exc


def safe_read_compose(path: Path) -> str:
    data = _safe_read(Path(path), "compose file", COMPOSE_MAX_BYTES, secret=False)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SafeInputError("compose file is not valid UTF-8") from exc


def _write_private(path: Path, data: bytes) -> None:
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise SafeInputError("cannot create private input copy") from exc
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            _require(written > 0, "cannot write private input copy")
            view = view[written:]
        os.fchmod(fd, 0o600)
        os.fsync(fd)
    finally:
        os.close(fd)


def _require_private_dir(out_dir: Path) -> None:
    try:
        info = os.lstat(out_dir)
    except OSError as exc:
        raise SafeInputError("private input directory is missing") from exc
    _require(stat.S_ISDIR(info.st_mode), "private input directory must be a directory")
    _require(not stat.S_ISLNK(info.st_mode), "private input directory must not be a symlink")
    _require(info.st_uid == os.geteuid(), "private input directory owner mismatch")
    _require((stat.S_IMODE(info.st_mode) & 0o077) == 0, "private input directory must be 0700")


def copy_inputs(env_path: Path, compose_path: Path, out_dir: Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    _require_private_dir(out_dir)
    env_text = safe_read_env(env_path)
    compose_text = safe_read_compose(compose_path)
    env_out = out_dir / "env"
    compose_out = out_dir / "compose.yml"
    _write_private(env_out, env_text.encode("utf-8"))
    _write_private(compose_out, compose_text.encode("utf-8"))
    return env_out, compose_out


def read_database_url(path: Path) -> str:
    text = safe_read_env(path)
    found = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise SafeInputError("malformed line in env file")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key != "DATABASE_URL":
            continue
        if found is not None:
            raise SafeInputError("duplicate DATABASE_URL in env file")
        if not value:
            raise SafeInputError("DATABASE_URL is empty")
        found = value
    if found is None:
        raise SafeInputError("DATABASE_URL is missing from env file")
    return found


def _yaml_nodes(node, seen: set[int]) -> None:
    if yaml is None:
        raise SafeInputError("PyYAML is required for semantic Compose validation")
    if getattr(node, "anchor", None):
        raise SafeInputError("compose YAML anchors and aliases are not allowed")
    if id(node) in seen:
        raise SafeInputError("compose YAML aliases are not allowed")
    seen.add(id(node))
    if isinstance(node, MappingNode):
        keys = set()
        for key_node, value_node in node.value:
            if not isinstance(key_node, ScalarNode) or not isinstance(key_node.value, str):
                raise SafeInputError("compose YAML keys must be strings")
            key = key_node.value
            if key == "<<":
                raise SafeInputError("compose YAML merge keys are not allowed")
            if key in keys:
                raise SafeInputError(f"duplicate compose YAML key: {key}")
            keys.add(key)
            _yaml_nodes(value_node, seen)
    elif isinstance(node, SequenceNode):
        for child in node.value:
            _yaml_nodes(child, seen)


def _load_compose_yaml(text: str) -> dict:
    if yaml is None:
        raise SafeInputError("PyYAML is required for semantic Compose validation")
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
    except Exception as exc:
        raise SafeInputError("compose file is not valid YAML") from exc
    if node is None:
        raise SafeInputError("compose file is empty")
    _yaml_nodes(node, set())
    try:
        doc = yaml.safe_load(text)
    except Exception as exc:
        raise SafeInputError("compose file is not valid YAML") from exc
    if not isinstance(doc, dict):
        raise SafeInputError("compose file must be a mapping")
    return doc


def load_compose_yaml(text: str) -> dict:
    """Load YAML after rejecting duplicate keys, anchors, aliases, and merges."""
    return _load_compose_yaml(text)


def _walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, child in value.items():
            if isinstance(key, str):
                yield key
            yield from _walk_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_strings(child)


def protected_hits(text: str) -> list[str]:
    return [token for token in PROTECTED_TOKENS if token in text]


def _parse_stage11_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        _require("=" in line, "malformed line in env file")
        key, _, value = line.partition("=")
        _require(key in STAGE11_ENV_KEYS, "unexpected key in env file")
        _require(key not in values, "duplicate key in env file")
        values[key] = value
    missing = [key for key in STAGE11_ENV_KEYS if key not in values]
    _require(not missing, "required key missing from env file")
    for key in STAGE11_ENV_KEYS:
        _require(values[key] != "", f"{key} missing from env file")
    return values


def assert_stage11_password_quality(password: str) -> None:
    if len(password) < STAGE11_PASSWORD_MIN_LENGTH:
        raise SafeInputError("POSTGRES_PASSWORD is too short")
    if len(password) > STAGE11_PASSWORD_MAX_LENGTH:
        raise SafeInputError("POSTGRES_PASSWORD is too long")
    if any(char not in STAGE11_PASSWORD_ALLOWED for char in password):
        raise SafeInputError("POSTGRES_PASSWORD uses reserved characters")
    lower = password.lower()
    if lower in STAGE11_FORBIDDEN_PASSWORDS:
        raise SafeInputError("POSTGRES_PASSWORD is a default placeholder")
    if any(token in lower for token in STAGE11_FORBIDDEN_PASSWORD_TOKENS):
        raise SafeInputError("POSTGRES_PASSWORD is a placeholder")


def validate_stage11_env(path: Path) -> dict[str, str]:
    values = _parse_stage11_env(safe_read_env(Path(path)))
    _require(values["POSTGRES_USER"] == EXPECTED_USER, "POSTGRES_USER mismatch")
    _require(values["POSTGRES_DB"] == EXPECTED_DB, "POSTGRES_DB mismatch")
    _require(
        values["STAGE11_EXPECTED_DB"] == EXPECTED_DB,
        "STAGE11_EXPECTED_DB mismatch",
    )
    _require(
        values["STAGE11_EXPECTED_PORT"] == EXPECTED_HOST_PORT,
        "STAGE11_EXPECTED_PORT mismatch",
    )
    _require(
        values["STAGE11_POSTGRES_PORT"] == EXPECTED_HOST_PORT,
        "STAGE11_POSTGRES_PORT mismatch",
    )
    password = values["POSTGRES_PASSWORD"]
    assert_stage11_password_quality(password)
    try:
        parts = urllib.parse.urlsplit(values["DATABASE_URL"])
        port = str(parts.port or "")
    except ValueError as exc:
        raise SafeInputError("DATABASE_URL is malformed") from exc
    _require(parts.scheme in ("postgres", "postgresql"), "DATABASE_URL scheme mismatch")
    _require(parts.hostname in ("localhost", "127.0.0.1"), "DATABASE_URL host mismatch")
    _require(port == EXPECTED_HOST_PORT, "DATABASE_URL port mismatch")
    _require(parts.path == f"/{EXPECTED_DB}", "DATABASE_URL database mismatch")
    _require(not parts.query and not parts.fragment, "DATABASE_URL must not have query or fragment")
    _require(parts.username == EXPECTED_USER, "DATABASE_URL user mismatch")
    _require(parts.password == password, "DATABASE_URL password mismatch")
    return values


def validate_stage11_compose(path: Path) -> None:
    text = safe_read_compose(path)
    doc = _load_compose_yaml(text)
    _require(set(doc) == EXPECTED_TOP_LEVEL_KEYS, "compose top-level keys are not allowed")
    _require(doc.get("name") == EXPECTED_PROJECT, "compose project name mismatch")

    services = doc.get("services")
    _require(isinstance(services, dict), "compose services must be a mapping")
    _require(set(services) == {EXPECTED_SERVICE}, "compose service set mismatch")
    service = services[EXPECTED_SERVICE]
    _require(isinstance(service, dict), "compose service definition is malformed")
    _require(set(service) == EXPECTED_SERVICE_KEYS, "compose service keys are not allowed")
    _require(service.get("image") == EXPECTED_IMAGE, "compose image mismatch")
    _require(service.get("container_name") == EXPECTED_CONTAINER, "compose container_name mismatch")
    _require(service.get("restart") == "no", "compose restart policy must be 'no'")
    environment = service.get("environment")
    if isinstance(environment, dict):
        for key in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
            value = environment.get(key)
            _require(isinstance(value, str) and ":?" in value, f"compose {key} must be required")
            _require(":-" not in value, f"compose {key} must not have a fallback")
    _require(environment == EXPECTED_ENVIRONMENT, "compose environment mismatch")
    ports = service.get("ports")
    _require(isinstance(ports, list) and len(ports) == 1, "compose published port mismatch")
    _require(isinstance(ports[0], str), "compose published port mismatch")
    _require("${" not in ports[0] and ":-" not in ports[0], "compose published port must be fixed")
    _require(ports == [EXPECTED_PORT], "compose published port mismatch")
    _require(
        service.get("volumes") == [f"{EXPECTED_VOLUME_KEY}:/var/lib/postgresql/data"],
        "compose data volume mapping mismatch",
    )
    _require(service.get("healthcheck") == EXPECTED_HEALTHCHECK, "compose healthcheck mismatch")
    _require(service.get("tmpfs") == ["/tmp"], "compose tmpfs mapping mismatch")

    volumes = doc.get("volumes")
    _require(isinstance(volumes, dict), "compose volumes must be a mapping")
    _require(set(volumes) == {EXPECTED_VOLUME_KEY}, "compose volume set mismatch")
    _require(
        volumes[EXPECTED_VOLUME_KEY] == {"name": EXPECTED_VOLUME},
        "compose volume definition mismatch",
    )

    for value in _walk_strings(doc):
        hits = protected_hits(value)
        if hits:
            raise SafeInputError(f"compose references protected resource: {hits[0]}")
        _require("0.0.0.0" not in value and "[::]" not in value, "compose uses a wildcard address")


def _safe_candidate_parent(path: Path) -> bool:
    safe_dirs = {Path(entry).resolve() for entry in SAFE_PATH.split(":") if entry}
    try:
        parent = path.parent.resolve()
    except OSError:
        return False
    return parent in safe_dirs


def resolve_psql_cmd(root: Path, candidate: str = "") -> str:
    root = Path(root).resolve()
    wrapper = (root / "db" / "scripts" / "psql-docker.sh").resolve()
    candidate = (candidate or "").strip()
    if not candidate:
        found = shutil.which("psql", path=SAFE_PATH)
        if not found:
            raise SafeInputError("psql is unavailable; set PSQL_CMD to the approved wrapper")
        candidate = found
    _no_control_chars(candidate, "PSQL_CMD")
    _require(candidate == candidate.strip(), "PSQL_CMD must not contain surrounding whitespace")
    path = Path(candidate)
    _require(path.is_absolute(), "PSQL_CMD must be an absolute path")
    if path.resolve() == wrapper:
        try:
            info = os.lstat(wrapper)
        except OSError as exc:
            raise SafeInputError("approved psql wrapper is missing") from exc
        _require(stat.S_ISREG(info.st_mode), "approved psql wrapper must be a regular file")
        _require(info.st_uid == os.geteuid(), "approved psql wrapper owner mismatch")
        _require((stat.S_IMODE(info.st_mode) & 0o002) == 0, "approved psql wrapper is other-writable")
        _require(os.access(wrapper, os.X_OK), "approved psql wrapper is not executable")
        return str(wrapper)

    _require(_safe_candidate_parent(path), "PSQL_CMD is not in an approved tool directory")
    try:
        info = path.lstat()
    except OSError as exc:
        raise SafeInputError("PSQL_CMD is missing") from exc
    _require(stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode), "PSQL_CMD must be a regular file or symlink")
    try:
        real = path.resolve(strict=True)
        real_info = real.stat()
    except OSError as exc:
        raise SafeInputError("PSQL_CMD target is missing") from exc
    _require(stat.S_ISREG(real_info.st_mode), "PSQL_CMD target must be a regular file")
    _require(real_info.st_uid == 0, "PSQL_CMD target must be root-owned")
    _require((stat.S_IMODE(real_info.st_mode) & 0o022) == 0, "PSQL_CMD target must not be group/other writable")
    _require(os.access(real, os.X_OK), "PSQL_CMD target is not executable")
    return str(path)


def _cmd_copy(args) -> int:
    copy_inputs(Path(args.env), Path(args.compose), Path(args.out_dir))
    return 0


def _cmd_read_url(args) -> int:
    print(read_database_url(Path(args.path)))
    return 0


def _cmd_validate_compose(args) -> int:
    validate_stage11_compose(Path(args.path))
    return 0


def _cmd_validate_stage11_env(args) -> int:
    validate_stage11_env(Path(args.path))
    return 0


def _cmd_resolve_psql(args) -> int:
    print(resolve_psql_cmd(Path(args.root), args.candidate))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    copy_parser = sub.add_parser("copy")
    copy_parser.add_argument("--env", required=True)
    copy_parser.add_argument("--compose", required=True)
    copy_parser.add_argument("--out-dir", required=True)
    copy_parser.set_defaults(func=_cmd_copy)

    read_parser = sub.add_parser("read-database-url")
    read_parser.add_argument("--path", required=True)
    read_parser.set_defaults(func=_cmd_read_url)

    compose_parser = sub.add_parser("validate-stage11-compose")
    compose_parser.add_argument("--path", required=True)
    compose_parser.set_defaults(func=_cmd_validate_compose)

    env_parser = sub.add_parser("validate-stage11-env")
    env_parser.add_argument("--path", required=True)
    env_parser.set_defaults(func=_cmd_validate_stage11_env)

    psql_parser = sub.add_parser("resolve-psql")
    psql_parser.add_argument("--root", required=True)
    psql_parser.add_argument("--candidate", default="")
    psql_parser.set_defaults(func=_cmd_resolve_psql)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except SafeInputError as exc:
        print(f"safe-input: refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
