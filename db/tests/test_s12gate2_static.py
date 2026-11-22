#!/usr/bin/env python3
"""Pure static/offline tests for the nms-s12gate2 controls."""
from __future__ import annotations

import os
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
sys.path.insert(0, str(TESTS_DIR))

import s12gate2_env as envmod  # noqa: E402

PASS = 0
FAIL = 0
PASSWORD = "A1b2C3d4E5f6G7h8"


def ok(name, fn):
    global PASS, FAIL
    try:
        fn()
    except AssertionError:
        FAIL += 1
        print(f"FAIL: {name}")
    except Exception as exc:  # noqa: BLE001
        FAIL += 1
        print(f"FAIL: {name}: {type(exc).__name__}: {exc}")
    else:
        PASS += 1
        print(f"OK: {name}")


def expect_error(fn, label):
    try:
        fn()
    except envmod.S12Gate2Error:
        return
    raise AssertionError(f"{label} was accepted")


def example_values():
    values = envmod.parse_env_text((ROOT / ".env.s12gate2.example").read_text(encoding="utf-8"))
    values["POSTGRES_PASSWORD"] = PASSWORD
    values["DATABASE_URL"] = (
        f"postgresql://{envmod.DB_USER}:{PASSWORD}@{envmod.HOST}:{envmod.PORT}/{envmod.DATABASE}"
    )
    return values


def env_text(values):
    return "\n".join(f"{key}={values[key]}" for key in envmod.ENV_KEYS) + "\n"


def write_file(path, text, mode=0o600):
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)


def test_constants():
    assert envmod.PROJECT == "nms-s12gate2"
    assert envmod.SERVICE == "db-s12gate2"
    assert envmod.CONTAINER == "nms-db-s12gate2"
    assert envmod.VOLUME == "nms-pgdata-s12gate2"
    assert envmod.NETWORK == "nms-s12gate2_default"
    assert envmod.DATABASE == "nms_s12gate2"
    assert envmod.DB_USER == "nms_s12gate2"
    assert envmod.PORT == 55437
    assert envmod.IMAGE == "timescale/timescaledb:2.15.3-pg16"
    assert envmod.APPROVAL_REF == "LOCAL-G2-RPROV01-001"


def test_compose_valid():
    assert envmod.validate_compose_file() is True


def test_compose_rejections():
    source = (ROOT / "docker-compose.s12gate2.yml").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        cases = (
            ("port", source.replace("127.0.0.1:55437:5432", "127.0.0.1:55436:5432")),
            ("image", source.replace(envmod.IMAGE, "postgres:16")),
            ("project", source.replace("name: nms-s12gate2", "name: nms-stage12-test")),
            ("privileged", source.replace("    tmpfs:\n", "    privileged: true\n    tmpfs:\n")),
            ("network_mode", source.replace("    networks:\n      - s12gate2\n", "    network_mode: host\n")),
            ("duplicate", source.replace("    image: ", "    image: postgres:16\n    image: ", 1)),
        )
        for label, text in cases:
            path = base / f"{label}.yml"
            write_file(path, text, 0o644)
            expect_error(lambda path=path: envmod.validate_compose_file(path), f"compose {label}")


def test_env_parser_and_safety():
    values = example_values()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        path = base / ".env.s12gate2"
        write_file(path, env_text(values))
        loaded = envmod.load_env_file(path)
        assert loaded["DATABASE_URL"] == values["DATABASE_URL"]
        config = envmod.load_config(path)
        assert config.password == PASSWORD

        os.chmod(path, 0o644)
        expect_error(lambda: envmod.load_env_file(path), "env group/other mode")
        os.chmod(path, 0o600)

        real = base / "real.env"
        write_file(real, env_text(values))
        link = base / "link.env"
        os.symlink(real, link)
        expect_error(lambda: envmod.load_env_file(link), "env symlink")

        for label, text in (
            ("duplicate", env_text(values) + f"POSTGRES_USER={envmod.DB_USER}\n"),
            ("missing", env_text(values).replace("POSTGRES_DB=nms_s12gate2\n", "")),
            ("unknown", env_text(values) + "UNEXPECTED=value\n"),
            ("crlf", env_text(values).replace("\n", "\r\n")),
            ("export", env_text(values) + "export EXTRA=value\n"),
        ):
            bad = base / f"{label}.env"
            write_file(bad, text)
            expect_error(lambda bad=bad: envmod.load_env_file(bad), f"env {label}")


def test_env_values():
    values = example_values()
    config = envmod.validate_env_values(values)
    assert config.database_url.endswith("/nms_s12gate2")
    special = "A1b2C3d4E5f6!^&*+=~-"
    special_values = example_values()
    special_values["POSTGRES_PASSWORD"] = special
    special_values["DATABASE_URL"] = (
        f"postgresql://{envmod.DB_USER}:{special}@{envmod.HOST}:{envmod.PORT}/{envmod.DATABASE}"
    )
    envmod.validate_env_values(special_values)
    dollar_values = example_values()
    dollar_password = "A1b2C3d4E5f6G7h8$"
    dollar_values["POSTGRES_PASSWORD"] = dollar_password
    dollar_values["DATABASE_URL"] = (
        f"postgresql://{envmod.DB_USER}:{dollar_password}@{envmod.HOST}:{envmod.PORT}/{envmod.DATABASE}"
    )
    expect_error(lambda: envmod.validate_env_values(dollar_values), "compose-interpolated password")
    bad_cases = (
        ("POSTGRES_USER", "nms"),
        ("POSTGRES_DB", "nms_test"),
        ("S12GATE2_POSTGRES_PORT", "55436"),
        ("S12GATE2_EXPECTED_IMAGE", "postgres:16"),
        ("POSTGRES_PASSWORD", "short"),
        ("POSTGRES_PASSWORD", envmod.PASSWORD_PLACEHOLDER),
        ("DATABASE_URL", values["DATABASE_URL"].replace("127.0.0.1", "db.example.test")),
        ("DATABASE_URL", values["DATABASE_URL"].replace(":55437/", ":55436/")),
        ("DATABASE_URL", values["DATABASE_URL"].replace(f":{PASSWORD}@", ":wrongpassword@")),
        ("DATABASE_URL", values["DATABASE_URL"] + "?sslmode=disable"),
    )
    for key, value in bad_cases:
        candidate = dict(values)
        candidate[key] = value
        if key == "POSTGRES_PASSWORD" and value != envmod.PASSWORD_PLACEHOLDER:
            candidate["DATABASE_URL"] = candidate["DATABASE_URL"].replace(PASSWORD, value)
        expect_error(lambda candidate=candidate: envmod.validate_env_values(candidate), key)


def test_psql_command():
    assert envmod.resolve_psql_cmd(str(envmod.APPROVED_PSQL_WRAPPER)) == str(envmod.APPROVED_PSQL_WRAPPER)
    for bad in ("", "sh", "/bin/sh", "/bin/sh -c", "/bin/sh;id", "/missing/psql", "psql --no-psqlrc"):
        expect_error(lambda bad=bad: envmod.resolve_psql_cmd(bad), f"PSQL_CMD {bad!r}")


def test_passfile():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pgpass"
        envmod.write_passfile(path, PASSWORD)
        info = os.stat(path)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert path.read_text(encoding="utf-8") == (
            f"{envmod.HOST}:{envmod.PORT}:{envmod.DATABASE}:{envmod.DB_USER}:{PASSWORD}\n"
        )
        envmod.remove_passfile(path)
        assert not path.exists()
        envmod.remove_passfile(path)


def test_clean_environment():
    with mock.patch.dict(
        os.environ,
        {
            "PATH": "/usr/bin",
            "PGPASSWORD": "secret",
            "PGHOST": "bad",
            "DOCKER_HOST": "bad",
            "COMPOSE_FILE": "bad",
            "PSQL_CMD": "/bin/sh",
            "S12GATE2_ENV_FILE": "bad",
        },
        clear=True,
    ):
        clean = envmod.clean_env()
        assert clean == {"PATH": envmod.SAFE_PATH}
        libpq = envmod.libpq_env("/tmp/pgpass")
        assert libpq["PGPASSFILE"] == "/tmp/pgpass"
        assert "PGPASSWORD" not in libpq
        assert libpq["PGHOST"] == envmod.HOST


def approval_fixture(stamp=None, blocked=False):
    status = "approval recorded; probe creation remains blocked" if blocked else "approval recorded; probe execution pending"
    if stamp is None:
        # The approval validator enforces a bounded validity window, so the
        # fixture uses a current timestamp instead of a fixed literal.
        stamp = datetime.now(timezone.utc).isoformat()
    return (
        f"Reference {envmod.APPROVAL_REF}\n"
        f"Environment {envmod.PROJECT}\n"
        "Risk R-PROV-01\n"
        "Validity single-use\n"
        "Approver Bhaskar J Mudoi\n"
        "Role Owner\n"
        "Not authorized: production migration-12 retry\n"
        f"- UTC approval timestamp: {stamp}\n"
        f"Status: {status}\n"
    )


def test_approval_record():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "approval.md"
        write_file(path, approval_fixture())
        stamp = envmod.validate_approval_record(path)
        assert stamp.tzinfo is not None
        assert stamp.utcoffset().total_seconds() == 0
        write_file(path, approval_fixture("**REQUIRES CAPTURE**"))
        expect_error(lambda: envmod.validate_approval_record(path), "missing timestamp")
        write_file(path, approval_fixture(blocked=True))
        expect_error(lambda: envmod.validate_approval_record(path), "blocked status")
        write_file(path, approval_fixture().replace(envmod.APPROVAL_REF, "OTHER"))
        expect_error(lambda: envmod.validate_approval_record(path), "missing reference")


def test_source_contracts():
    compose = (ROOT / "docker-compose.s12gate2.yml").read_text(encoding="utf-8")
    env_example = (ROOT / ".env.s12gate2.example").read_text(encoding="utf-8")
    runner = (ROOT / "db/scripts/s12gate2-migrate.sh").read_text(encoding="utf-8")
    control = (ROOT / "scripts/s12gate2-run.sh").read_text(encoding="utf-8")
    probe = (ROOT / "db/tests/s12gate2_probe.py").read_text(encoding="utf-8")
    guard = (ROOT / "db/tests/s12gate2_guard.py").read_text(encoding="utf-8")
    wrapper = (ROOT / "db/scripts/s12gate2-psql-docker.sh").read_text(encoding="utf-8")

    for label, text in (
        ("compose", compose),
        ("env example", env_example),
        ("runner", runner),
        ("control", control),
        ("probe", probe),
    ):
        assert "nms-stage12-test" not in text, f"{label} references the main Stage 12 project"
        assert "55436" not in text, f"{label} references the main Stage 12 port"
        assert ".env.stage12-test" not in text, f"{label} references the main Stage 12 env file"

    assert "12_aggregates.sql" in runner
    assert "01_extensions_roles.sql" in runner
    assert "nms-s12gate2-migrations-01-12" in runner
    assert "--write-passfile" in runner
    assert "psql target identity mismatch" in runner
    assert "DATABASE_URL" not in runner
    assert "compose down -v --timeout 30" in control
    assert "-p \"$PROJECT\"" in control
    assert "--remove-orphans" not in control
    assert "docker rm" not in control
    assert "docker stop" not in control
    assert "docker rm" not in guard
    assert "docker stop" not in guard
    assert "compose down" not in guard
    assert "53300" in probe
    assert "42501" in probe
    assert "run_job" in probe
    assert "refresh_continuous_aggregate" in probe
    assert "capture" in probe
    assert "guard.existing" in probe
    assert "\nimport psycopg" not in probe
    assert "privileged" not in compose
    assert "network_mode" not in compose
    assert "env_file" not in compose
    assert "build:" not in compose
    assert "--user" in wrapper
    assert "PGPASSFILE" in wrapper
    assert "privileged" not in wrapper
    assert "ALTER DEFAULT PRIVILEGES" not in probe + runner + guard
    assert "migrations `01`–`11`" in probe or "migrations 01-11" in probe
    for token in ("nms-db-stage11", "nms-db-stage12", "nms-db-stage12-test"):
        assert token in guard, f"guard lacks protected container {token}"
    for port in range(55433, 55438):
        assert str(port) in guard or "range(55433, 55438)" in guard
    assert "REQUIRES CAPTURE" not in probe
    assert "production_authorized" in probe
    assert "stop_conditions" in probe


def main():
    tests = (
        ("constants", test_constants),
        ("compose valid", test_compose_valid),
        ("compose rejections", test_compose_rejections),
        ("env parser and safety", test_env_parser_and_safety),
        ("env values", test_env_values),
        ("PSQL_CMD", test_psql_command),
        ("passfile", test_passfile),
        ("clean environment", test_clean_environment),
        ("approval record", test_approval_record),
        ("source contracts", test_source_contracts),
    )
    for name, fn in tests:
        ok(name, fn)
    print(f"\n{ PASS } passed, { FAIL } failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
