#!/usr/bin/env python3
"""Fail-closed guard for the isolated nms-s12gate2 disposable probe."""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import s12gate2_env as envmod

ROOT = envmod.ROOT
PROTECTED_CONTAINERS = (
    "nms-db-stage11",
    "nms-db-stage12",
    "nms-db-stage12-probe",
    "nms-db-stage12-test",
)
PROTECTED_VOLUMES = (
    "nms-pgdata-stage11",
    "nms-pgdata-stage11-test",
    "nms-pgdata-stage12",
    "nms-pgdata-stage12-probe",
    "nms-pgdata-stage12-test",
)
PROTECTED_NETWORKS = (
    "nms-stage11-test_default",
    "nms-stage12-probe_default",
    "nms-stage12-test_default",
)
PROTECTED_PROJECTS = (
    "nms-stage11-test",
    "nms-stage12-probe",
    "nms-stage12-test",
)
PROTECTED_PORTS = tuple(range(55433, 55438))
ABSENCE_PATTERNS = ("no such", "not found", "no such object")


class GuardError(RuntimeError):
    pass


def _require(condition, message):
    if not condition:
        raise GuardError(message)


def _docker_path():
    for candidate in ("/usr/bin/docker", "/usr/local/bin/docker"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise GuardError("docker is unavailable at an approved path")


def _run(argv, timeout=30, check=True):
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=envmod.clean_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GuardError(f"command failed: {argv[0]}: {type(exc).__name__}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        suffix = f": {detail[-1]}" if detail else ""
        raise GuardError(f"command failed: {' '.join(argv[:3])}{suffix}")
    return proc


def _is_absence(stderr):
    lowered = (stderr or "").lower()
    return any(pattern in lowered for pattern in ABSENCE_PATTERNS)


def _inspect(kind, name):
    proc = _run(
        [_docker_path(), "inspect", "--type", kind, name],
        check=False,
    )
    if proc.returncode == 0:
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise GuardError(f"cannot parse docker inspect output for {kind} {name}") from exc
        _require(isinstance(data, list) and len(data) == 1, f"unexpected inspect result for {kind} {name}")
        return data[0]
    if proc.returncode == 1 and _is_absence(proc.stderr):
        return None
    raise GuardError(f"cannot inspect {kind} {name}")


def _project_container_ids():
    proc = _run(
        [
            _docker_path(),
            "ps",
            "-a",
            "--no-trunc",
            "--filter",
            f"label=com.docker.compose.project={envmod.PROJECT}",
            "--format",
            "{{.ID}}",
        ],
        check=False,
    )
    _require(proc.returncode == 0, "cannot list project containers")
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _check_docker():
    envmod.validate_runtime_overrides()
    for key in os.environ:
        if key.startswith(("DOCKER_", "COMPOSE_", "PG", "DATABASE_URL")):
            raise GuardError(f"inherited environment override is not allowed: {key}")
        if key.startswith("PSQL") and key != "PSQL_CMD":
            raise GuardError(f"inherited environment override is not allowed: {key}")
    docker = _docker_path()
    context = _run([docker, "context", "show"]).stdout.strip()
    _require(context == "default", f"unexpected Docker context: {context}")
    _run([docker, "compose", "version"])
    _run([docker, "info"])


def _listening_ports():
    for ss in ("/usr/bin/ss", "/usr/sbin/ss", "/bin/ss"):
        if os.path.isfile(ss) and os.access(ss, os.X_OK):
            proc = _run([ss, "-ltnH"], check=False)
            if proc.returncode == 0:
                ports = set()
                for line in proc.stdout.splitlines():
                    fields = line.split()
                    if len(fields) < 4:
                        continue
                    local = fields[3]
                    try:
                        ports.add(int(local.rsplit(":", 1)[1]))
                    except (IndexError, ValueError):
                        continue
                return ports
    for lsof in ("/usr/bin/lsof", "/usr/sbin/lsof", "/bin/lsof"):
        if os.path.isfile(lsof) and os.access(lsof, os.X_OK):
            proc = _run([lsof, "-nP", "-iTCP", "-sTCP:LISTEN"], check=False)
            _require(proc.returncode == 0, "cannot inspect listening ports")
            ports = set()
            for line in proc.stdout.splitlines():
                match = re.search(r":(\d+)\s+\(LISTEN\)", line)
                if match:
                    ports.add(int(match.group(1)))
            return ports
    raise GuardError("neither ss nor lsof is available at an approved path for listener checks")


def _check_ports_clear(allow_target_port=False, require_target_port=False):
    listeners = _listening_ports()
    blocked = sorted(
        port
        for port in PROTECTED_PORTS
        if port in listeners and not (allow_target_port and port == envmod.PORT)
    )
    _require(not blocked, f"protected or target port is in use: {blocked}")
    if require_target_port:
        _require(allow_target_port, "target port requirement without exact-target allowance")
        _require(envmod.PORT in listeners, "exact target port 55437 is not listening")


def _check_protected_not_target():
    _require(envmod.CONTAINER not in PROTECTED_CONTAINERS, "target container collides with protected resources")
    _require(envmod.VOLUME not in PROTECTED_VOLUMES, "target volume collides with protected resources")
    _require(envmod.NETWORK not in PROTECTED_NETWORKS, "target network collides with protected resources")
    _require(envmod.PROJECT not in PROTECTED_PROJECTS, "target project collides with protected resources")


def _check_target_absent():
    _require(not _project_container_ids(), "target project containers already exist")
    _require(_inspect("container", envmod.CONTAINER) is None, "target container already exists")
    _require(_inspect("volume", envmod.VOLUME) is None, "target volume already exists")
    _require(_inspect("network", envmod.NETWORK) is None, "target network already exists")


def _labels(data):
    labels = data.get("Config", {}).get("Labels") or {}
    _require(isinstance(labels, dict), "container labels are malformed")
    return labels


def _environment(data):
    values = {}
    for item in data.get("Config", {}).get("Env") or []:
        key, separator, value = str(item).partition("=")
        _require(separator == "=", "container environment is malformed")
        values[key] = value
    return values


def _check_image_identity(container):
    image = _inspect("image", envmod.IMAGE)
    _require(image is not None, "expected image is missing from the local Docker image store")
    _require(image.get("Id") == container.get("Image"), "target container image id mismatch")
    digests = image.get("RepoDigests") or []
    _require(isinstance(digests, list), "target image digests are malformed")
    _require(
        any(
            isinstance(digest, str)
            and digest.startswith("timescale/timescaledb@sha256:")
            for digest in digests
        ),
        "target image has no expected repository digest",
    )


def _check_target_existing(require_running, require_healthy, expected_password=None):
    ids = _project_container_ids()
    _require(len(ids) == 1, "target project must have exactly one container")
    container = _inspect("container", envmod.CONTAINER)
    _require(container is not None, "target container is missing")
    _require(container.get("Id") == ids[0], "target project container id mismatch")
    _require(container.get("Name", "").lstrip("/") == envmod.CONTAINER, "target container name mismatch")
    _require(container.get("Config", {}).get("Image") == envmod.IMAGE, "target container image mismatch")
    _check_image_identity(container)

    labels = _labels(container)
    _require(labels.get("com.docker.compose.project") == envmod.PROJECT, "target project label mismatch")
    _require(labels.get("com.docker.compose.service") == envmod.SERVICE, "target service label mismatch")

    environment = _environment(container)
    _require(environment.get("POSTGRES_USER") == envmod.DB_USER, "target database user mismatch")
    _require(environment.get("POSTGRES_DB") == envmod.DATABASE, "target database name mismatch")
    _require(environment.get("TIMESCALEDB_TELEMETRY") == "off", "target telemetry setting mismatch")
    password = environment.get("POSTGRES_PASSWORD", "")
    _require(envmod.PASSWORD_RE.fullmatch(password) is not None, "target password is missing or unsafe")
    _require(password != envmod.PASSWORD_PLACEHOLDER, "target password still uses the placeholder")
    if expected_password is not None:
        _require(password == expected_password, "target password does not match the approved env file")

    state = container.get("State") or {}
    if require_running:
        _require(state.get("Running") is True, "target container is not running")
    if require_healthy:
        health = (state.get("Health") or {}).get("Status")
        _require(health == "healthy", "target container is not healthy")

    ports = (container.get("NetworkSettings") or {}).get("Ports") or {}
    expected_ports = {
        "5432/tcp": [
            {
                "HostIp": envmod.HOST,
                "HostPort": str(envmod.PORT),
            }
        ]
    }
    if state.get("Running") is True:
        _require(ports == expected_ports, "target port mapping mismatch")
    else:
        _require(ports in ({}, None), "stopped target has an unexpected port mapping")

    mounts = container.get("Mounts") or []
    volume_mounts = [item for item in mounts if item.get("Type") == "volume"]
    other_mounts = [item for item in mounts if item.get("Type") != "volume"]
    _require(len(volume_mounts) == 1, "target must have exactly one volume mount")
    mount = volume_mounts[0]
    _require(mount.get("Name") == envmod.VOLUME, "target volume name mismatch")
    _require(mount.get("Destination") == "/var/lib/postgresql/data", "target volume destination mismatch")
    _require(mount.get("RW") is True, "target data volume is not writable")
    _require(len(other_mounts) <= 1, "target has unexpected mounts")
    if other_mounts:
        tmpfs = other_mounts[0]
        _require(tmpfs.get("Type") == "tmpfs", "target has an unexpected non-volume mount")
        _require(tmpfs.get("Destination") == "/tmp", "target tmpfs destination mismatch")
        _require(tmpfs.get("RW") is True, "target tmpfs is not writable")

    networks = (container.get("NetworkSettings") or {}).get("Networks") or {}
    _require(set(networks) == {envmod.NETWORK}, "target network attachment mismatch")

    _check_volume_identity()
    _check_network_identity()


def _check_volume_identity():
    volume = _inspect("volume", envmod.VOLUME)
    _require(volume is not None, "target volume is missing")
    _require(volume.get("Name") == envmod.VOLUME, "target volume inspect name mismatch")
    _require(volume.get("Driver") == "local", "target volume driver mismatch")
    volume_labels = volume.get("Labels") or {}
    _require(volume_labels.get("com.docker.compose.project") == envmod.PROJECT, "target volume project label mismatch")
    _require(volume_labels.get("com.docker.compose.volume") == envmod.VOLUME_LABEL, "target volume label mismatch")


def _check_network_identity():
    network = _inspect("network", envmod.NETWORK)
    _require(network is not None, "target network is missing")
    _require(network.get("Name") == envmod.NETWORK, "target network inspect name mismatch")
    _require(network.get("Driver") == "bridge", "target network driver mismatch")
    network_labels = network.get("Labels") or {}
    _require(network_labels.get("com.docker.compose.project") == envmod.PROJECT, "target network project label mismatch")
    _require(network_labels.get("com.docker.compose.network") == envmod.NETWORK_LABEL, "target network label mismatch")


def _check_target_for_teardown(expected_password=None):
    ids = _project_container_ids()
    container = _inspect("container", envmod.CONTAINER)
    if container is None:
        _require(not ids, "target project has containers but the target container is missing")
        if _inspect("volume", envmod.VOLUME) is not None:
            _check_volume_identity()
        if _inspect("network", envmod.NETWORK) is not None:
            _check_network_identity()
        return False
    _check_target_existing(
        require_running=False,
        require_healthy=False,
        expected_password=expected_password,
    )
    return (container.get("State") or {}).get("Running") is True


def _snapshot_protected():
    containers = {}
    for name in PROTECTED_CONTAINERS:
        data = _inspect("container", name)
        if data is None:
            containers[name] = {"present": False}
        else:
            state = data.get("State") or {}
            containers[name] = {
                "present": True,
                "id": data.get("Id"),
                "state": state.get("Status"),
                "image": (data.get("Config") or {}).get("Image"),
            }
    volumes = {}
    for name in PROTECTED_VOLUMES:
        data = _inspect("volume", name)
        if data is None:
            volumes[name] = {"present": False}
        else:
            volumes[name] = {
                "present": True,
                "driver": data.get("Driver"),
                "labels": data.get("Labels") or {},
            }
    networks = {}
    for name in PROTECTED_NETWORKS:
        data = _inspect("network", name)
        if data is None:
            networks[name] = {"present": False}
        else:
            networks[name] = {
                "present": True,
                "driver": data.get("Driver"),
                "labels": data.get("Labels") or {},
            }
    return {"containers": containers, "volumes": volumes, "networks": networks}


def _write_snapshot(path, snapshot):
    path = Path(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise GuardError(f"cannot write protected-resource snapshot: {exc.strerror}") from exc
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, json.dumps(snapshot, sort_keys=True).encode("utf-8"))
    finally:
        os.close(fd)


def _read_snapshot(path):
    path = Path(path)
    try:
        info = os.lstat(path)
        _require(stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode), "protected-resource snapshot is not a regular file")
        _require(info.st_uid == os.geteuid(), "protected-resource snapshot owner mismatch")
        _require(stat.S_IMODE(info.st_mode) & 0o077 == 0, "protected-resource snapshot mode is too broad")
        _require(info.st_size <= 65536, "protected-resource snapshot is too large")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise GuardError(f"cannot read protected-resource snapshot: {type(exc).__name__}") from exc
    _require(isinstance(data, dict), "protected-resource snapshot is malformed")
    return data


def _check_protected_unchanged(snapshot):
    current = _snapshot_protected()
    _require(current == snapshot, "protected resources changed during the probe")


def _validate_environment(env_file):
    envmod.validate_runtime_overrides()
    config = envmod.load_config(env_file)
    envmod.validate_compose_file()
    return config


def initial(env_file):
    _validate_environment(env_file)
    approval_timestamp = envmod.validate_approval_record()
    envmod.validate_approval_freshness(approval_timestamp)
    envmod.resolve_psql_cmd()
    _check_docker()
    _check_protected_not_target()
    _check_ports_clear()
    _check_target_absent()


def existing(env_file):
    # Content and scope are validated here; freshness is not required, so an
    # expired approval cannot block a safe teardown capture. The target
    # identity, image, protected-resource and protected-port checks below are
    # unchanged.
    config = _validate_environment(env_file)
    envmod.validate_approval_record()
    envmod.resolve_psql_cmd()
    _check_docker()
    _check_protected_not_target()
    _check_target_existing(
        require_running=True,
        require_healthy=True,
        expected_password=config.password,
    )
    _check_ports_clear(allow_target_port=True, require_target_port=True)


def teardown(env_file, phase, snapshot_path):
    config = _validate_environment(env_file)
    _check_docker()
    _check_protected_not_target()
    if phase == "pre":
        _require(snapshot_path is not None, "teardown pre requires --snapshot")
        running = _check_target_for_teardown(expected_password=config.password)
        _check_ports_clear(allow_target_port=running, require_target_port=running)
        _write_snapshot(snapshot_path, _snapshot_protected())
        return
    _require(snapshot_path is not None, "teardown post requires --snapshot")
    _check_target_absent()
    _check_ports_clear()
    _check_protected_unchanged(_read_snapshot(snapshot_path))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("initial", "existing", "teardown"))
    parser.add_argument("--env-file", default=str(envmod.DEFAULT_ENV_FILE))
    parser.add_argument("--phase", choices=("pre", "post"), default="pre")
    parser.add_argument("--snapshot")
    args = parser.parse_args(argv)
    try:
        if args.mode == "initial":
            initial(args.env_file)
        elif args.mode == "existing":
            existing(args.env_file)
        else:
            teardown(args.env_file, args.phase, args.snapshot)
    except (GuardError, envmod.S12Gate2Error) as exc:
        print(f"s12gate2 guard: {exc}", file=sys.stderr)
        return 1
    print(f"s12gate2 guard: OK ({args.mode}{' ' + args.phase if args.mode == 'teardown' else ''})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
