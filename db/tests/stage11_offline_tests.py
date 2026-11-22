#!/usr/bin/env python3
"""Offline Stage 11 preflight and guard tests. No Docker, psql, or database."""
from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
sys.path.insert(0, str(TESTS_DIR))

import safe_input  # noqa: E402
import stage11_guard as guard  # noqa: E402
from stage12_offline_tests import assert_no_credential_argv_or_output  # noqa: E402

PREFLIGHT = ROOT / "db" / "scripts" / "stage11-preflight.sh"
CONTROL = ROOT / "scripts" / "stage11-test-up.sh"
GUARD = ROOT / "db" / "tests" / "stage11_guard.py"
ENV_EXAMPLE = ROOT / ".env.stage11-test.example"
GITIGNORE = ROOT / ".gitignore"

PASSWORD = "Stage11-Test-Password-1"
URL = f"postgresql://nms:{PASSWORD}@localhost:55434/nms_stage11_test"
PROTECTED_RESOURCES = (
    "nms_test",
    "nms-db-test",
    "nms-pgdata-test",
    "nms_stage12_test",
    "nms_stage12_test_runner_fail",
    "nms_stage12_probe",
    "nms-db-stage12",
    "nms-pgdata-stage12",
    "nms-pgdata-stage12-test",
    "nms-stage12-test",
    "nms-db-stage12-test",
    "nms-stage12-probe",
    "nms-stage12-test_default",
    "nms-stage12-probe_default",
    "nms-db-stage12-probe",
    "nms-pgdata-stage12-probe",
    "nms_s12gate2_default",
    "nms-s12gate2",
    "nms-s12gate2_default",
    "nms-db-s12gate2",
    "nms-pgdata-s12gate2",
    "nms_s12gate2",
    "docker-compose.db-test.yml",
    "docker-compose.stage12-test.yml",
    "docker-compose.s12gate2.yml",
    "55433",
    "55435",
    "55436",
    "55437",
)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def deny_pattern(text: str) -> str:
    match = re.search(r"^DENY_RE='([^']+)'$", text, re.MULTILINE)
    if not match:
        raise AssertionError("DENY_RE assignment not found")
    return match.group(1)


def stage11_env_text(**overrides: str) -> str:
    values = {
        "POSTGRES_USER": "nms",
        "POSTGRES_PASSWORD": PASSWORD,
        "POSTGRES_DB": "nms_stage11_test",
        "STAGE11_POSTGRES_PORT": "55434",
        "STAGE11_EXPECTED_DB": "nms_stage11_test",
        "STAGE11_EXPECTED_PORT": "55434",
        "DATABASE_URL": URL,
    }
    values.update(overrides)
    return "\n".join(f"{key}={value}" for key, value in values.items()) + "\n"


def write_private_text(path: Path, text: str, mode: int = 0o600) -> None:
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)


class Stage11PreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = read(PREFLIGHT)

    def test_no_url_in_argv_or_output_and_no_sourcing(self) -> None:
        assert_no_credential_argv_or_output("db/scripts/stage11-preflight.sh")
        self.assertNotIn("set -a", self.text)
        self.assertNotIn('. "$ENV_FILE"', self.text)
        self.assertNotIn("source \"$ENV_FILE\"", self.text)
        self.assertIn("load_env_file()", self.text)
        self.assertIn('printf -v "$key" \'%s\' "$value"', self.text)
        self.assertIn("unexpected key in env file", self.text)
        self.assertIn("duplicate key in env file", self.text)
        self.assertIn("malformed line in env file", self.text)

    def test_safe_input_copy_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            out = base / "private"
            out.mkdir(mode=0o700)
            env = base / "env"
            env.write_text(f"DATABASE_URL={URL}\n", encoding="utf-8")
            os.chmod(env, 0o600)
            compose = base / "compose.yml"
            compose.write_text(read(ROOT / "docker-compose.stage11-test.yml"), encoding="utf-8")
            os.chmod(compose, 0o644)
            env_copy, compose_copy = safe_input.copy_inputs(env, compose, out)
            self.assertEqual(stat.S_IMODE(env_copy.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(compose_copy.stat().st_mode), 0o600)
            self.assertEqual(safe_input.read_database_url(env_copy), URL)

            os.chmod(env, 0o644)
            with self.assertRaises(safe_input.SafeInputError):
                safe_input.copy_inputs(env, compose, out)
            os.chmod(env, 0o600)

            link = base / "link"
            link.symlink_to(env)
            with self.assertRaises(safe_input.SafeInputError):
                safe_input.copy_inputs(link, compose, out)

            hardlink = base / "hardlink"
            os.link(env, hardlink)
            with self.assertRaises(safe_input.SafeInputError):
                safe_input.copy_inputs(env, compose, out)
            hardlink.unlink()

            fifo = base / "fifo"
            os.mkfifo(fifo)

            def timeout_handler(signum, frame):
                raise TimeoutError("safe input open blocked")

            previous = signal.signal(signal.SIGALRM, timeout_handler)
            signal.alarm(2)
            try:
                with self.assertRaises(safe_input.SafeInputError):
                    safe_input.copy_inputs(fifo, compose, out)
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)

            os.chmod(out, 0o755)
            with self.assertRaises(safe_input.SafeInputError):
                safe_input.copy_inputs(env, compose, out)

    def test_denylist_covers_every_protected_resource(self) -> None:
        pattern = deny_pattern(self.text)
        for token in PROTECTED_RESOURCES:
            with self.subTest(token=token):
                self.assertIsNotNone(re.search(pattern, f"prefix {token} suffix"))
        for token in (
            "nms_stage11_test",
            "nms-db-stage11",
            "nms-pgdata-stage11",
            "nms-stage11-test",
            "55434",
        ):
            with self.subTest(allowed=token):
                self.assertIsNone(re.search(pattern, f"prefix {token} suffix"))

    def test_denylist_matches_actual_network_names(self) -> None:
        pattern = deny_pattern(self.text)
        for token in (
            "nms-stage12-test_default",
            "nms-stage12-probe_default",
            "nms-s12gate2_default",
        ):
            with self.subTest(token=token):
                self.assertIsNotNone(re.search(pattern, f"prefix {token} suffix"))

    def test_denylist_reports_only_line_numbers(self) -> None:
        self.assertIn('grep -nE "$DENY_RE" "$file"', self.text)
        self.assertIn("grep -vE '^[0-9]+:[[:space:]]*#'", self.text)
        self.assertIn("cut -d: -f1", self.text)
        self.assertNotIn('echo "$deny_hits"', self.text)
        self.assertLess(
            self.text.index('scan_denylist "$ENV_FILE"'),
            self.text.index("command -v docker"),
        )
        self.assertLess(
            self.text.index('scan_denylist "$COMPOSE_FILE"'),
            self.text.index("command -v docker"),
        )
        self.assertLess(
            self.text.index('scan_denylist "$COMPOSE_FILE"'),
            self.text.index('ctx="$(docker_bounded context show'),
        )

    def test_unsafe_overrides_are_rejected(self) -> None:
        for variable in (
            "PGHOST",
            "PGHOSTADDR",
            "PGPASSWORD",
            "PGPASSFILE",
            "PGOPTIONS",
            "PGSSLMODE",
            "DOCKER_CONFIG",
            "COMPOSE_FILE",
            "COMPOSE_ENV_FILES",
        ):
            self.assertIn(variable, self.text)
        unsafe_at = self.text.index("UNSAFE_VARS=(")
        check_at = self.text.index('for v in "${UNSAFE_VARS[@]}"; do')
        unset_at = self.text.index('for v in "${ENV_KEYS[@]}"; do\n  unset "$v"')
        self.assertLess(unsafe_at, check_at)
        self.assertLess(check_at, unset_at)

    def test_passfile_and_local_psql_contract(self) -> None:
        self.assertIn('mktemp "$ROOT/.stage11-pgpass-XXXXXX"', self.text)
        self.assertIn('chmod 600 "$PASSFILE"', self.text)
        self.assertIn("stage12_passfile.py", self.text)
        self.assertIn("--url-stdin", self.text)
        self.assertIn("--conninfo", self.text)
        self.assertIn("command -v psql", self.text)
        self.assertIn('PSQL_BIN="$(command -v psql)"', self.text)
        self.assertIn('case "$PSQL_BIN" in', self.text)
        self.assertIn("local psql path is not absolute", self.text)
        self.assertIn('[ -x "$PSQL_BIN" ]', self.text)
        self.assertIn('"$PSQL_BIN" "$PSQL_CONNINFO"', self.text)
        self.assertNotIn('"$PSQL_CMD"', self.text)
        self.assertIn("default_transaction_read_only=on", self.text)
        self.assertIn("statement_timeout=5000", self.text)
        self.assertIn("lock_timeout=5000", self.text)
        self.assertIn("connect_timeout=5", self.text)
        self.assertIn("transaction_read_only", self.text)
        self.assertIn("current_setting('transaction_read_only')", self.text)
        self.assertIn("live transaction is not read-only", self.text)
        self.assertIn("live server port is not $EXPECTED_CONTAINER_PORT", self.text)
        self.assertIn("timeout --signal=TERM --kill-after=2s", self.text)
        self.assertIn('"$PSQL_BIN" "$PSQL_CONNINFO" -X -q -tA -w', self.text)

    def test_child_process_environment_scrubs_extra_secrets(self) -> None:
        for variable in (
            "CALLER_DATABASE_URL",
            "STAGE12_MAIN_DATABASE_URL",
            "STAGE12_RUNNER_FAILURE_DATABASE_URL",
            "DOCKER_AUTH_CONFIG",
        ):
            self.assertIn(f"-u {variable}", self.text)
        self.assertIn(
            'for v in "${UNSAFE_VARS[@]}"; do\n  SECRET_ENV_UNSET+=(-u "$v")',
            self.text,
        )
        control = read(CONTROL)
        for variable in (
            "PGHOSTADDR",
            "CALLER_DATABASE_URL",
            "STAGE12_MAIN_DATABASE_URL",
            "STAGE12_RUNNER_FAILURE_DATABASE_URL",
            "DOCKER_AUTH_CONFIG",
        ):
            self.assertIn(f"-u {variable}", control)
        for variable in (
            "PGHOSTADDR",
            "CALLER_DATABASE_URL",
            "STAGE12_MAIN_DATABASE_URL",
            "STAGE12_RUNNER_FAILURE_DATABASE_URL",
            "DOCKER_AUTH_CONFIG",
        ):
            self.assertIn(variable, guard.SENSITIVE_ENV_KEYS)

    def test_cleanup_preserves_status(self) -> None:
        self.assertIn("trap cleanup EXIT", self.text)
        self.assertIn("local status=$?", self.text)
        self.assertIn('return "$status"', self.text)
        self.assertIn('rm -f -- "$PASSFILE"', self.text)
        self.assertIn('rm -rf -- "$PRIVATE_DIR"', self.text)
        self.assertIn("exit 130", self.text)
        self.assertIn("exit 143", self.text)

    def test_full_phase_requires_exported_caller_url(self) -> None:
        self.assertIn('if [ "$PHASE" = "full" ] && [ -z "${PRE[DATABASE_URL]}" ]; then', self.text)
        self.assertIn("DATABASE_URL is not exported", self.text)

    def test_compose_errors_are_not_masked(self) -> None:
        self.assertIn("pub_rc=$?", self.text)
        self.assertNotIn("port db-stage11 5432 2>/dev/null || true", self.text)

    def test_preflight_requires_exact_loopback_and_env_validation(self) -> None:
        self.assertIn('[ "$pub" = "127.0.0.1:$EXPECTED_PORT" ]', self.text)
        self.assertNotIn('*":$EXPECTED_PORT")', self.text)
        self.assertIn("validate-stage11-env", self.text)
        self.assertIn("env file failed Stage 11 credential validation", self.text)
        self.assertLess(
            self.text.index("validate-stage11-compose"),
            self.text.index("validate-stage11-env"),
        )
        self.assertLess(
            self.text.index("validate-stage11-env"),
            self.text.index("command -v docker"),
        )

    def test_docker_calls_are_bounded(self) -> None:
        self.assertIn("DOCKER_TIMEOUT_SECONDS=30", self.text)
        self.assertIn("DOCKER_KILL_AFTER_SECONDS=5", self.text)
        self.assertIn("command -v timeout", self.text)
        self.assertIn("docker_bounded()", self.text)
        self.assertIn('timeout \\\n    --signal=TERM', self.text)
        self.assertIn('"${DOCKER_TIMEOUT_SECONDS}s" docker "$@"', self.text)
        self.assertNotIn('env "${SECRET_ENV_UNSET[@]}" docker ', self.text)

    def test_semantic_compose_validation_replaces_regex_identity(self) -> None:
        for token in (
            "SAFE_INPUT",
            "validate-stage11-compose",
            "copy \\\n  --env",
            "compose file failed semantic validation",
            "ENV_FILE=\"$PRIVATE_DIR/env\"",
            "COMPOSE_FILE=\"$PRIVATE_DIR/compose.yml\"",
        ):
            self.assertIn(token, self.text)
        self.assertNotIn("check_compose_identity", self.text)
        self.assertLess(
            self.text.index("validate-stage11-compose"),
            self.text.index("command -v docker"),
        )
        self.assertLess(
            self.text.index("copy \\\n  --env"),
            self.text.index("scan_denylist \"$ENV_FILE\""),
        )

    def test_stage11_compose_semantics_reject_bypasses(self) -> None:
        raw = read(ROOT / "docker-compose.stage11-test.yml")
        safe_input.validate_stage11_compose(ROOT / "docker-compose.stage11-test.yml")
        container_line = "    container_name: nms-db-stage11\n"
        variants = (
            raw.replace(container_line, container_line + "    privileged : true\n"),
            raw.replace(container_line, container_line + "    build : .\n"),
            raw.replace(container_line, container_line + "    network_mode : host\n"),
            raw.replace(container_line, container_line + "    networks:\n      - default\n"),
            raw.replace(container_line, container_line + "    extends:\n      file: other.yml\n"),
            raw.replace("services:\n", "services:\n  db-stage11:\n    image: busybox\n"),
            raw.replace("volumes:\n", "include:\n  - other.yml\nvolumes:\n"),
            raw.replace("      - pgdata-stage11:/var/lib/postgresql/data\n", "      - pgdata-stage11:/var/lib/postgresql/data\n      - /etc:/host-etc\n"),
            raw.replace("      - \"127.0.0.1:55434:5432\"", "      - \"0.0.0.0:55434:5432\""),
            raw.replace("      - \"127.0.0.1:55434:5432\"", "      - \"127.0.0.1:55435:5432\""),
            raw.replace("      - \"127.0.0.1:55434:5432\"", "      - \"${STAGE11_POSTGRES_PORT:-55434}:5432\""),
            raw.replace("      - \"127.0.0.1:55434:5432\"", "      - \"127.0.0.1:${STAGE11_POSTGRES_PORT:?set STAGE11_POSTGRES_PORT}:5432\""),
            raw.replace("      POSTGRES_PASSWORD: \"${POSTGRES_PASSWORD:?set a unique non-placeholder POSTGRES_PASSWORD}\"", "      POSTGRES_PASSWORD: \"${POSTGRES_PASSWORD:-placeholder}\""),
            raw.replace("      POSTGRES_USER: \"${POSTGRES_USER:?set POSTGRES_USER}\"", "      POSTGRES_USER: \"${POSTGRES_USER:-nms}\""),
            raw.replace("      POSTGRES_DB: \"${POSTGRES_DB:?set POSTGRES_DB}\"", "      POSTGRES_DB: \"${POSTGRES_DB:-nms_stage11_test}\""),
            raw.replace('pg_isready -U \\"$${POSTGRES_USER:?set POSTGRES_USER}\\" -d \\"$${POSTGRES_DB:?set POSTGRES_DB}\\"', 'pg_isready -U $${POSTGRES_USER:-nms} -d $${POSTGRES_DB:-nms_stage11_test}'),
            raw.replace("  pgdata-stage11:\n    name: nms-pgdata-stage11\n", "  pgdata-stage11:\n    name: nms-pgdata-stage12-probe\n"),
            raw.replace("name: nms-stage11-test\n", "name: nms-stage12-test_default\n"),
            raw.replace("services:\n", "x: &anchor 1\nservices:\n"),
            raw.replace("    image: timescale/timescaledb:2.15.3-pg16\n", "    image: timescale/timescaledb:2.15.3-pg16\n    image: busybox\n"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "compose.yml"
            for variant in variants:
                self.assertNotEqual(variant, raw)
                path.write_text(variant, encoding="utf-8")
                os.chmod(path, 0o600)
                with self.subTest(variant=variant[:40]):
                    with self.assertRaises(safe_input.SafeInputError):
                        safe_input.validate_stage11_compose(path)

    def test_psql_resolver_accepts_only_approved_candidates(self) -> None:
        wrapper = ROOT / "db" / "scripts" / "psql-docker.sh"
        self.assertEqual(safe_input.resolve_psql_cmd(ROOT, str(wrapper)), str(wrapper))
        self.assertEqual(safe_input.resolve_psql_cmd(ROOT, ""), shutil.which("psql", path=safe_input.SAFE_PATH))
        for candidate in (
            "/tmp/psql",
            "psql",
            "/usr/bin/../tmp/psql",
            f"{wrapper} --extra",
            f"{wrapper}\n--extra",
        ):
            with self.subTest(candidate=candidate):
                with self.assertRaises(safe_input.SafeInputError):
                    safe_input.resolve_psql_cmd(ROOT, candidate)

class Stage11EnvironmentTests(unittest.TestCase):
    def assert_env_rejected(self, text: str, mode: int = 0o600) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            write_private_text(path, text, mode)
            with self.assertRaises(safe_input.SafeInputError):
                safe_input.validate_stage11_env(path)

    def test_env_accepts_valid_loopback_urls(self) -> None:
        for host in ("localhost", "127.0.0.1"):
            url = f"postgresql://nms:{PASSWORD}@{host}:55434/nms_stage11_test"
            with self.subTest(host=host), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "env"
                write_private_text(path, stage11_env_text(DATABASE_URL=url))
                values = safe_input.validate_stage11_env(path)
                self.assertEqual(values["POSTGRES_USER"], "nms")
                self.assertEqual(values["POSTGRES_DB"], "nms_stage11_test")

    def test_password_policy(self) -> None:
        safe_input.assert_stage11_password_quality(PASSWORD)
        for password in (
            "too-short",
            "A" * 15,
            "A" * 129,
            PASSWORD + "!",
            "change-me-1234567890",
            "placeholder-password",
            "Stage11-Test-Only-1",
        ):
            with self.subTest(password=password[:20]):
                with self.assertRaises(safe_input.SafeInputError):
                    safe_input.assert_stage11_password_quality(password)

    def test_env_rejects_weak_or_placeholder_password(self) -> None:
        for password in ("short", "A" * 129, PASSWORD + "!", "change-me-1234567890"):
            url = f"postgresql://nms:{password}@localhost:55434/nms_stage11_test"
            with self.subTest(password=password[:20]):
                self.assert_env_rejected(
                    stage11_env_text(POSTGRES_PASSWORD=password, DATABASE_URL=url)
                )

    def test_env_rejects_identity_mismatch(self) -> None:
        for overrides in (
            {"POSTGRES_USER": "postgres"},
            {"POSTGRES_DB": "nms_stage12_test"},
            {"STAGE11_EXPECTED_DB": "nms_stage12_test"},
            {"STAGE11_POSTGRES_PORT": "55435"},
            {"STAGE11_EXPECTED_PORT": "55435"},
        ):
            with self.subTest(overrides=overrides):
                self.assert_env_rejected(stage11_env_text(**overrides))

    def test_env_rejects_url_mismatch(self) -> None:
        urls = (
            f"postgresql://nms:{PASSWORD}@localhost:55435/nms_stage11_test",
            f"postgresql://nms:{PASSWORD}@db-stage11:55434/nms_stage11_test",
            f"postgresql://nms:{PASSWORD}@localhost:55434/nms_stage12_test",
            f"postgresql://other:{PASSWORD}@localhost:55434/nms_stage11_test",
            f"postgresql://nms:wrong-password-123@localhost:55434/nms_stage11_test",
            URL + "?sslmode=disable",
            URL + "#fragment",
            URL.replace("postgresql://", "mysql://"),
        )
        for url in urls:
            with self.subTest(url=url[:60]):
                self.assert_env_rejected(stage11_env_text(DATABASE_URL=url))

    def test_env_rejects_unsafe_file_and_shape(self) -> None:
        text = stage11_env_text()
        cases = (
            text + "EXTRA=1\n",
            text + "POSTGRES_USER=nms\n",
            text.replace("POSTGRES_DB=nms_stage11_test\n", ""),
            "garbage\n" + text,
            stage11_env_text(DATABASE_URL=""),
        )
        for case in cases:
            with self.subTest(case=case[:40]):
                self.assert_env_rejected(case)
        self.assert_env_rejected(text, mode=0o644)


class Stage11GuardTests(unittest.TestCase):
    def test_safe_env_reader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            path.write_text(f"DATABASE_URL={URL}\n", encoding="utf-8")
            os.chmod(path, 0o600)
            self.assertEqual(guard._parse_database_url(guard._read_env_text(path)), URL)

            os.chmod(path, 0o644)
            with self.assertRaises(RuntimeError):
                guard._read_env_text(path)

            os.chmod(path, 0o600)
            link = Path(tmp) / "link"
            link.symlink_to(path)
            with self.assertRaises(RuntimeError):
                guard._read_env_text(link)

    def test_env_parser_rejects_unexpected_shapes(self) -> None:
        with self.assertRaises(RuntimeError):
            guard._parse_database_url("")
        with self.assertRaises(RuntimeError):
            guard._parse_database_url("DATABASE_URL=\n")
        with self.assertRaises(RuntimeError):
            guard._parse_database_url(f"DATABASE_URL={URL}\nDATABASE_URL={URL}\n")
        with self.assertRaises(RuntimeError):
            guard._parse_database_url("not-an-assignment\n")

    def test_env_reader_rejects_oversized_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "env"
            path.write_text("x" * (guard.ENV_MAX_BYTES + 1), encoding="utf-8")
            os.chmod(path, 0o600)
            with self.assertRaises(RuntimeError):
                guard._read_env_text(path)

    def test_env_reader_rejects_fifo_and_hardlink_without_blocking(self) -> None:
        def timeout_handler(signum, frame):
            raise TimeoutError("safe env open blocked")

        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "fifo"
            os.mkfifo(fifo)
            previous = signal.signal(signal.SIGALRM, timeout_handler)
            signal.alarm(2)
            try:
                with self.assertRaises(RuntimeError):
                    guard._read_env_text(fifo)
            finally:
                signal.alarm(0)
                signal.signal(signal.SIGALRM, previous)

            path = Path(tmp) / "env"
            path.write_text(f"DATABASE_URL={URL}\n", encoding="utf-8")
            os.chmod(path, 0o600)
            hardlink = Path(tmp) / "hardlink"
            os.link(path, hardlink)
            with self.assertRaises(RuntimeError):
                guard._read_env_text(path)

    def test_env_reader_checks_file_identity(self) -> None:
        text = read(GUARD)
        self.assertIn("O_NONBLOCK", text)
        self.assertIn("follow_symlinks=False", text)
        self.assertIn("st_dev", text)
        self.assertIn("st_ino", text)
        self.assertIn("env file changed while opening", text)

    def test_preflight_env_allowlist(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "PATH": "/bin",
                "HOME": "/tmp",
                "DATABASE_URL": "old",
                "PGHOSTADDR": "203.0.113.10",
                "PGPASSWORD": "secret",
                "DOCKER_HOST": "unix:///tmp/docker.sock",
                "DOCKER_AUTH_CONFIG": "secret",
                "CALLER_DATABASE_URL": URL,
                "STAGE12_MAIN_DATABASE_URL": URL,
                "STAGE12_RUNNER_FAILURE_DATABASE_URL": URL,
                "POSTGRES_PASSWORD": "secret",
            },
            clear=True,
        ):
            child = guard._preflight_env(URL)
        self.assertEqual(
            child,
            {"PATH": guard.SAFE_PATH, "HOME": "/tmp", "DATABASE_URL": URL},
        )
        for key in (
            "PGHOSTADDR",
            "PGPASSWORD",
            "DOCKER_HOST",
            "DOCKER_AUTH_CONFIG",
            "CALLER_DATABASE_URL",
            "STAGE12_MAIN_DATABASE_URL",
            "STAGE12_RUNNER_FAILURE_DATABASE_URL",
            "POSTGRES_PASSWORD",
        ):
            self.assertNotIn(key, child)

    def test_target_url_rejects_non_local_host(self) -> None:
        config = guard.TARGETS["stage11"]
        with self.assertRaises(RuntimeError):
            guard._validate_target_url(
                "postgresql://nms:pass@203.0.113.10:55434/nms_stage11_test",
                "stage11",
                config,
            )

    def test_target_routing_preserves_stage12(self) -> None:
        with mock.patch.dict(os.environ, {"NMS_TEST_TARGET": "stage12"}, clear=True):
            target, config = guard._target()
        self.assertEqual(target, "stage12")
        self.assertTrue(config["preflight"][0].endswith("stage12-preflight.sh"))
        self.assertIn("--mode", config["preflight"])
        self.assertIn("rerun", config["preflight"])
        self.assertIn("--strict-url", config["preflight"])
        with mock.patch.dict(os.environ, {"NMS_TEST_TARGET": "stage11"}, clear=True):
            target, config = guard._target()
        self.assertEqual(target, "stage11")
        self.assertNotIn("--strict-url", config["preflight"])
        with mock.patch.dict(os.environ, {"NMS_TEST_TARGET": "invalid"}, clear=True):
            with self.assertRaises(RuntimeError):
                guard._target()

    def test_enforce_uses_bounded_child_without_secret_diagnostics(self) -> None:
        guard._enforced = False
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "env"
            env_file.write_text(f"DATABASE_URL={URL}\n", encoding="utf-8")
            os.chmod(env_file, 0o600)
            proc = mock.Mock()
            proc.returncode = 1
            proc.communicate.return_value = (
                "stdout-secret",
                "stage11-preflight: refused: safe reason\n"
                f"stage11-preflight: refused: DATABASE_URL={URL}\n"
                f"DATABASE_URL={URL}\n"
                "untrusted diagnostic\n",
            )
            stdout = io.StringIO()
            stderr = io.StringIO()
            with mock.patch.dict(guard.TARGETS["stage11"], {"env_file": env_file}):
                with mock.patch.dict(
                    os.environ,
                    {
                        "NMS_TEST_TARGET": "stage11",
                        "PATH": "/bin",
                        "PGPASSWORD": "secret",
                        "POSTGRES_PASSWORD": "secret",
                    },
                    clear=True,
                ):
                    with mock.patch.object(guard.subprocess, "Popen", return_value=proc) as popen:
                        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                            with self.assertRaises(RuntimeError):
                                guard.enforce()
                    self.assertNotIn("DATABASE_URL", os.environ)
                    self.assertNotIn("PGPASSWORD", os.environ)
                    self.assertNotIn("POSTGRES_PASSWORD", os.environ)
            command = popen.call_args.args[0]
            options = popen.call_args.kwargs
            self.assertNotIn(URL, " ".join(command))
            self.assertEqual(options["env"]["DATABASE_URL"], URL)
            self.assertNotIn("PGPASSWORD", options["env"])
            self.assertNotIn("POSTGRES_PASSWORD", options["env"])
            self.assertIs(options["stdin"], guard.subprocess.DEVNULL)
            self.assertTrue(options["start_new_session"])
            self.assertEqual(
                proc.communicate.call_args.kwargs["timeout"],
                guard.PREFLIGHT_TIMEOUT_SECONDS,
            )
            self.assertNotIn("stdout-secret", stderr.getvalue())
            self.assertIn("stage11-preflight: refused: safe reason", stderr.getvalue())
            self.assertNotIn("DATABASE_URL=", stderr.getvalue())
            self.assertNotIn("untrusted diagnostic", stderr.getvalue())
            self.assertEqual(stdout.getvalue(), "")
            guard._enforced = False
            guard._enforced_target = None

    def test_enforce_scrubs_secrets_after_timeout(self) -> None:
        guard._enforced = False
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / "env"
            env_file.write_text(f"DATABASE_URL={URL}\n", encoding="utf-8")
            os.chmod(env_file, 0o600)
            proc = mock.Mock()
            proc.communicate.side_effect = guard.subprocess.TimeoutExpired("preflight", 1)
            with mock.patch.dict(guard.TARGETS["stage11"], {"env_file": env_file}):
                with mock.patch.dict(
                    os.environ,
                    {
                        "NMS_TEST_TARGET": "stage11",
                        "PGPASSWORD": "secret",
                        "POSTGRES_PASSWORD": "secret",
                    },
                    clear=True,
                ):
                    with mock.patch.object(guard.subprocess, "Popen", return_value=proc):
                        with mock.patch.object(guard, "_terminate_process_group"):
                            with self.assertRaises(RuntimeError):
                                guard.enforce()
                    self.assertNotIn("DATABASE_URL", os.environ)
                    self.assertNotIn("PGPASSWORD", os.environ)
                    self.assertNotIn("POSTGRES_PASSWORD", os.environ)
        guard._enforced = False
        guard._enforced_target = None

    def test_target_switch_after_enforcement_is_refused(self) -> None:
        guard._enforced = True
        guard._enforced_target = "stage11"
        try:
            with mock.patch.object(
                guard, "_target", return_value=("stage12", guard.TARGETS["stage12"])
            ):
                with self.assertRaises(RuntimeError):
                    guard.enforce()
        finally:
            guard._enforced = False
            guard._enforced_target = None

    def test_guard_source_has_timeout_process_group_and_sanitizer(self) -> None:
        text = read(GUARD)
        self.assertIn("start_new_session=True", text)
        self.assertIn("stdin=subprocess.DEVNULL", text)
        self.assertIn("timeout=PREFLIGHT_TIMEOUT_SECONDS", text)
        self.assertIn("os.killpg", text)
        self.assertIn("_sanitize_diagnostic", text)
        self.assertIn("SENSITIVE_DIAGNOSTIC_TOKENS", text)
        self.assertIn("sys.stderr.write(f\"{line}\\n\")", text)
        self.assertNotIn("sys.stderr.write(preflight_stderr)", text)
        self.assertNotIn("proc.stdout + proc.stderr", text)


class Stage11ControlTests(unittest.TestCase):
    def test_control_does_not_source_env_and_preserves_order(self) -> None:
        text = read(CONTROL)
        self.assertNotIn("set -a", text)
        self.assertNotIn('. "$ENV"', text)
        self.assertIn("read_database_url", text)
        self.assertIn('--env-file "$ENV_SEALED"', text)
        self.assertIn('--compose-file "$COMPOSE_SEALED"', text)
        self.assertIn("safe_input.py", text)
        pre = text.index('"$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" --phase pre')
        config = text.index("validate_compose_config\n    DATABASE_URL_VALUE", pre)
        up = text.index("docker compose --env-file", config)
        full = text.index("--phase full")
        self.assertLess(pre, config)
        self.assertLess(config, up)
        self.assertLess(up, full)
        self.assertIn('DATABASE_URL="$DATABASE_URL_VALUE"', text)
        self.assertIn("-u PGPASSWORD", text)
        self.assertIn("-u DATABASE_URL", text)

    def test_control_rejects_extra_args_and_bounds_compose(self) -> None:
        text = read(CONTROL)
        self.assertIn('refuse "unexpected argument: $1"', text)
        self.assertIn("command -v timeout", text)
        self.assertIn("COMPOSE_TIMEOUT_SECONDS=180", text)
        self.assertIn("COMPOSE_CONFIG_TIMEOUT_SECONDS=60", text)
        self.assertIn("COMPOSE_WAIT_TIMEOUT_SECONDS=120", text)
        self.assertIn("config --quiet >/dev/null 2>&1", text)
        self.assertIn("--wait-timeout", text)
        self.assertIn('"${COMPOSE_TIMEOUT_SECONDS}s"', text)
        self.assertIn("down -v --remove-orphans", text)
        pre = text.index('"$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" --phase pre')
        config = text.index("validate_compose_config\n    DATABASE_URL_VALUE", pre)
        up = text.index("docker compose --env-file", config)
        self.assertLess(pre, config)
        self.assertLess(config, up)
        down = text.index('"$PREFLIGHT" --env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED" --phase pre', up)
        down_config = text.index("validate_compose_config\n    strip_docker_env timeout", down)
        down_cmd = text.index("down -v --remove-orphans", down_config)
        self.assertLess(down, down_config)
        self.assertLess(down_config, down_cmd)

    def test_example_and_gitignore_are_safe(self) -> None:
        example = read(ENV_EXAMPLE)
        self.assertIn("data, not shell code", example)
        self.assertIn("read -rsp", example)
        self.assertIn("PGHOSTADDR", example)
        self.assertIn("POSTGRES_PASSWORD=\n", example)
        self.assertIn("DATABASE_URL=\n", example)
        self.assertIn("16-128 characters", example)
        self.assertIn("127.0.0.1:55434", example)
        self.assertNotIn("set -a; . ./.env.stage11-test", example)
        self.assertIn(".stage11-pgpass-*", read(GITIGNORE))
        self.assertIn(".stage11-inputs-*", read(GITIGNORE))


if __name__ == "__main__":
    unittest.main()
