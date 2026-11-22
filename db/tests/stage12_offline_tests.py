#!/usr/bin/env python3
"""Pure offline tests for Stage 12 parser, approval, and fingerprint helpers.

These tests do not import stage12_guard in the test process, never connect to
PostgreSQL, and never contact Docker. The guard is exercised only through an
isolated subprocess fixture with fake preflight behavior. All fixtures are
temporary and offline.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
sys.path.insert(0, str(TESTS_DIR))

import stage12_env as envmod  # noqa: E402
import stage12_fingerprint as fp  # noqa: E402
import stage12_job_matching as job_matching  # noqa: E402

PASS = 0
FAIL = 0
NOW = datetime(2026, 10, 20, 12, 0, 0, tzinfo=timezone.utc)
PASSWORD = "A1b2C3d4E5f6G7h8"
MAIN_URL = f"postgresql://nms:{PASSWORD}@localhost:55436/{envmod.EXPECTED_DB}"
FAILURE_URL = f"postgresql://nms:{PASSWORD}@localhost:55436/{envmod.FAILURE_DB}"


def ok(name: str, fn) -> None:
    global PASS, FAIL
    try:
        fn()
    except AssertionError:
        FAIL += 1
        print(f"FAIL: {name}")
    except Exception as exc:  # noqa: BLE001
        FAIL += 1
        print(f"FAIL: {name}: {type(exc).__name__}")
    else:
        PASS += 1
        print(f"OK: {name}")


def expect_error(fn, label: str) -> None:
    try:
        fn()
    except envmod.Stage12Error:
        return
    raise AssertionError(f"{label} was accepted")


def valid_values() -> dict[str, str]:
    return {
        "POSTGRES_USER": "nms",
        "POSTGRES_PASSWORD": PASSWORD,
        "POSTGRES_DB": envmod.EXPECTED_DB,
        "STAGE12_POSTGRES_PORT": envmod.EXPECTED_PORT,
        "STAGE12_EXPECTED_DB": envmod.EXPECTED_DB,
        "STAGE12_EXPECTED_PORT": envmod.EXPECTED_PORT,
        "STAGE12_EXPECTED_PROJECT": envmod.EXPECTED_PROJECT,
        "STAGE12_EXPECTED_SERVICE": envmod.EXPECTED_SERVICE,
        "STAGE12_EXPECTED_CONTAINER": envmod.EXPECTED_CONTAINER,
        "STAGE12_EXPECTED_VOLUME": envmod.EXPECTED_VOLUME,
        "STAGE12_EXPECTED_VOLUME_LABEL": envmod.EXPECTED_VOLUME_LABEL,
        "STAGE12_EXPECTED_IMAGE": envmod.EXPECTED_IMAGE,
        "DATABASE_URL": MAIN_URL,
        "STAGE12_RUNNER_FAILURE_DATABASE_URL": FAILURE_URL,
    }


def env_text(values: dict[str, str]) -> str:
    return "\n".join(f"{key}={values[key]}" for key in envmod.ENV_KEYS) + "\n"


def write_file(path: Path, text: str, mode: int = 0o600) -> None:
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)


def _trailing_backslash_count(line: str) -> int:
    count = 0
    for char in reversed(line):
        if char != "\\":
            break
        count += 1
    return count


def shell_logical_statements(text: str) -> list[tuple[int, str]]:
    """Join backslash-continued physical lines into executable statements.

    This is a deliberately narrow, line-oriented helper for the Stage 12 shell
    sources. It is not a general-purpose shell parser and does not model
    here-docs, quote-sensitive continuation semantics, or full shell grammar.
    """
    statements: list[tuple[int, str]] = []
    buffer = ""
    start_line = 0
    for number, line in enumerate(text.splitlines(), 1):
        if not buffer:
            start_line = number
        if _trailing_backslash_count(line) % 2 == 1:
            buffer += line[:-1]
            continue
        buffer += line
        statements.append((start_line, buffer))
        buffer = ""
    if buffer:
        statements.append((start_line, buffer))
    return [
        (number, statement)
        for number, statement in statements
        if statement.strip() and not statement.lstrip().startswith("#")
    ]


def shell_code_statements(path: str) -> list[tuple[int, str]]:
    text = (ROOT / path).read_text(encoding="utf-8")
    return shell_logical_statements(text)


def shell_code_text(path: str) -> str:
    return "\n".join(statement for _, statement in shell_code_statements(path))


def mask_single_quoted_spans(text: str) -> str:
    """Replace single-quoted shell text with spaces, preserving positions."""
    out: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    for char in text:
        if in_single:
            out.append(" ")
            if char == "'":
                in_single = False
            continue
        if escaped:
            out.append(char)
            escaped = False
            continue
        if char == "\\":
            out.append(char)
            escaped = True
            continue
        if char == "'" and not in_double:
            out.append(" ")
            in_single = True
            continue
        if char == '"':
            in_double = not in_double
            out.append(char)
            continue
        out.append(char)
    return "".join(out)


_URL_VARIABLE_RE = re.compile(
    r"\$(?:\{(?P<braced>DATABASE_URL|CALLER_DATABASE_URL)\}"
    r"|(?P<plain>DATABASE_URL|CALLER_DATABASE_URL))(?![A-Za-z0-9_])"
)

_EXTERNAL_COMMAND_RE = re.compile(
    r'(?:"\$PSQL_CMD"|\bpsql\b|\bpython3\b|\bdocker\b|\b(?:sh|bash)\b'
    r'|(?:"[^"]*"|\'[^\']*\'|\S+)\.sh\b'
    r'|"\$ROOT/db/(?:scripts|tests)/[^"]+"'
    r'|\$ROOT/db/(?:scripts|tests)/\S+)'
)

_OUTPUT_COMMAND_RE = re.compile(
    r"(?:^|[;|&()]|\b(?:then|do|else)\b)\s*"
    r"(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*(?:echo|printf)\b"
)


def _shell_command_segments(statement: str) -> list[str]:
    segments: list[str] = []
    start = 0
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(statement):
        if escaped:
            escaped = False
            continue
        if char == "\\" and not in_single:
            escaped = True
            continue
        if char == "'" and not in_double:
            in_single = not in_single
            continue
        if char == '"' and not in_single:
            in_double = not in_double
            continue
        if not in_single and not in_double and char in ";|&":
            segment = statement[start:index]
            if segment.strip():
                segments.append(segment)
            start = index + 1
    segment = statement[start:]
    if segment.strip():
        segments.append(segment)
    return segments


def shell_url_expansions(statement: str) -> list[tuple[int, str]]:
    masked = mask_single_quoted_spans(statement)
    found: list[tuple[int, str]] = []
    for match in _URL_VARIABLE_RE.finditer(masked):
        position = match.start()
        backslashes = 0
        index = position - 1
        while index >= 0 and masked[index] == "\\":
            backslashes += 1
            index -= 1
        if backslashes % 2 == 1:
            continue
        found.append((position, match.group(0)))
    return found


def external_command_url_uses(statement: str) -> list[tuple[str, str]]:
    uses: list[tuple[str, str]] = []
    for segment in _shell_command_segments(statement):
        masked = mask_single_quoted_spans(segment)
        expansions = shell_url_expansions(segment)
        for command in _EXTERNAL_COMMAND_RE.finditer(masked):
            for position, token in expansions:
                if position >= command.end():
                    uses.append((command.group(0), token))
                    break
    return uses


def output_command_url_uses(statement: str) -> list[tuple[str, str]]:
    uses: list[tuple[str, str]] = []
    for segment in _shell_command_segments(statement):
        masked = mask_single_quoted_spans(segment)
        expansions = shell_url_expansions(segment)
        for command in _OUTPUT_COMMAND_RE.finditer(masked):
            for position, token in expansions:
                if position >= command.end():
                    uses.append((command.group(0), token))
                    break
    return uses


def _is_sanctioned_passfile_stdin(statements, index: int) -> bool:
    statement = statements[index][1].strip()
    if not re.fullmatch(
        r"printf\s+'%s'\s+\"\$(?:CALLER_)?DATABASE_URL\"\s*\|",
        statement,
    ):
        return False
    if index + 1 >= len(statements):
        return False
    next_statement = statements[index + 1][1]
    return (
        "stage12_passfile.py" in next_statement
        and "--url-stdin" in next_statement
    )


def assert_no_credential_argv_or_output(path: str) -> None:
    statements = shell_code_statements(path)
    for index, (number, statement) in enumerate(statements):
        argv_uses = external_command_url_uses(statement)
        assert not argv_uses, (
            f"{path}:{number}: URL in external command argv: {argv_uses}"
        )
        output_uses = output_command_url_uses(statement)
        if output_uses and _is_sanctioned_passfile_stdin(statements, index):
            output_uses = []
        assert not output_uses, (
            f"{path}:{number}: URL written by echo/printf: {output_uses}"
        )


def quiet_main(argv: list[str]) -> int:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return envmod.main(argv)


def test_env_file_safety() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        path = base / ".env.stage12-test"
        write_file(path, env_text(valid_values()))
        values = envmod.load_env_file(path)
        assert values["POSTGRES_DB"] == envmod.EXPECTED_DB
        envmod.validate_env_file_safety(path)

        os.chmod(path, 0o644)
        expect_error(lambda: envmod.load_env_file(path), "env group/other mode")
        expect_error(lambda: envmod.validate_env_file_safety(path), "env safety mode")

        os.chmod(path, 0o600)
        expect_error(
            lambda: envmod.load_env_file(path, euid=os.geteuid() + 1),
            "env owner",
        )
        expect_error(
            lambda: envmod.validate_env_file_safety(path, euid=os.geteuid() + 1),
            "env safety owner",
        )

        real = base / "real.env"
        write_file(real, env_text(valid_values()))
        link = base / "link.env"
        os.symlink(real, link)
        expect_error(lambda: envmod.load_env_file(link), "env symlink")
        expect_error(lambda: envmod.validate_env_file_safety(link), "env safety symlink")

        missing = base / "missing.env"
        expect_error(lambda: envmod.load_env_file(missing), "env missing")
        expect_error(lambda: envmod.validate_env_file_safety(missing), "env safety missing")

        big = base / "big.env"
        write_file(big, "A" * (envmod.ENV_MAX_BYTES + 1))
        expect_error(lambda: envmod.load_env_file(big), "env too large")

        expect_error(lambda: envmod.load_env_file(base), "env directory")
        expect_error(lambda: envmod.validate_env_file_safety(base), "env safety directory")


def test_env_parser() -> None:
    values = envmod.parse_env_text(env_text(valid_values()))
    assert values["DATABASE_URL"] == MAIN_URL
    for mutate in (
        lambda text: text + "POSTGRES_USER=nms\n",
        lambda text: text.replace("POSTGRES_DB=nms_stage12_test\n", ""),
        lambda text: text + "UNEXPECTED=value\n",
        lambda text: text + "malformed\n",
        lambda text: text.replace("\n", "\r\n"),
    ):
        expect_error(lambda: envmod.parse_env_text(mutate(env_text(valid_values()))), "env")


def test_env_values() -> None:
    config = envmod.validate_env_values(valid_values())
    assert config.main_url.database == envmod.EXPECTED_DB
    assert config.failure_url.database == envmod.FAILURE_DB
    bad_cases = (
        ("DATABASE_URL", MAIN_URL.replace(envmod.EXPECTED_DB, "nms_test")),
        ("STAGE12_RUNNER_FAILURE_DATABASE_URL", MAIN_URL),
        ("STAGE12_RUNNER_FAILURE_DATABASE_URL", FAILURE_URL.replace(envmod.FAILURE_DB, "nms_stage11_test")),
        ("STAGE12_EXPECTED_PORT", "55434"),
        ("POSTGRES_DB", "nms_test"),
        ("STAGE12_EXPECTED_IMAGE", "postgres:16"),
        ("POSTGRES_PASSWORD", "short"),
        ("DATABASE_URL", MAIN_URL.replace("//nms:", "//other:")),
        ("DATABASE_URL", MAIN_URL.replace(f":{PASSWORD}@", ":wrongpassword@")),
        ("DATABASE_URL", MAIN_URL.replace(":55436/", ":55435/")),
        ("DATABASE_URL", MAIN_URL.replace("localhost", "db.example.test")),
        ("DATABASE_URL", MAIN_URL + "?sslmode=disable"),
    )
    for key, value in bad_cases:
        values = valid_values()
        values[key] = value
        if key == "STAGE12_RUNNER_FAILURE_DATABASE_URL" and value == MAIN_URL:
            values["DATABASE_URL"] = MAIN_URL
        expect_error(lambda: envmod.validate_env_values(values), key)


def approval_text(stamp: datetime, database: str = envmod.FAILURE_DB) -> str:
    raw = stamp.isoformat().replace("+00:00", "Z")
    return f"database={database}\napproved_at={raw}\n"


def test_approval() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        path = base / "runner-failure.approval"
        write_file(path, approval_text(NOW - timedelta(hours=1)))
        stamp = envmod.validate_approval_file(path, now=NOW)
        assert stamp.tzinfo is not None

        expect_error(
            lambda: envmod.validate_approval_file(path, now=NOW + timedelta(hours=25)),
            "stale approval",
        )
        expect_error(
            lambda: envmod.validate_approval_file(path, now=NOW - timedelta(hours=2)),
            "future approval",
        )

        for text in (
            approval_text(NOW - timedelta(hours=1), database=envmod.EXPECTED_DB),
            approval_text(NOW - timedelta(hours=1)).replace("approved_at=", "approved_at=not-a-time"),
            approval_text(NOW - timedelta(hours=1)).replace("Z", "+01:00"),
            approval_text(NOW - timedelta(hours=1)).replace("Z", ""),
            approval_text(NOW - timedelta(hours=1)) + "extra=value\n",
            approval_text(NOW - timedelta(hours=1)).replace("database=", "#database="),
            "database=nms_stage12_test_runner_fail\n",
            "database=nms_stage12_test_runner_fail\ndatabase=nms_stage12_test_runner_fail\n",
            "",
        ):
            write_file(path, text)
            expect_error(lambda: envmod.validate_approval_file(path, now=NOW), "approval content")

        write_file(path, approval_text(NOW - timedelta(hours=1)), mode=0o644)
        expect_error(lambda: envmod.validate_approval_file(path, now=NOW), "approval mode")

        real = base / "real.approval"
        write_file(real, approval_text(NOW - timedelta(hours=1)))
        link = base / "link.approval"
        os.symlink(real, link)
        expect_error(lambda: envmod.validate_approval_file(link, now=NOW), "approval symlink")

        expect_error(
            lambda: envmod.validate_approval_file(
                path, now=NOW, euid=os.geteuid() + 1
            ),
            "approval owner",
        )
        expect_error(
            lambda: envmod.validate_approval_file(base, now=NOW),
            "approval directory",
        )
        expect_error(
            lambda: envmod.resolve_approval_path("relative.approval"),
            "relative approval path",
        )

        with mock.patch.dict(os.environ, {"HOME": tmp}):
            assert envmod.default_approval_path() == base / ".config/nms/stage12/runner-failure.approval"


def test_child_env() -> None:
    config = envmod.validate_env_values(valid_values())
    base = {
        "PATH": "/usr/bin",
        "HOME": "/home/test",
        "DATABASE_URL": MAIN_URL,
        "STAGE12_MAIN_DATABASE_URL": MAIN_URL,
        "POSTGRES_USER": "nms",
        "POSTGRES_PASSWORD": PASSWORD,
        "PGPASSWORD": PASSWORD,
        "DOCKER_HOST": "tcp://example",
        "STAGE12_APPROVAL_FILE": "/tmp/should-not-leak",
    }
    rerun = envmod.build_child_env(base, "rerun", config)
    assert rerun["DATABASE_URL"] == MAIN_URL
    assert FAILURE_URL not in rerun.values()
    assert "POSTGRES_PASSWORD" not in rerun
    assert "PGPASSWORD" not in rerun
    assert "DOCKER_HOST" not in rerun
    assert "STAGE12_MAIN_DATABASE_URL" not in rerun
    assert "STAGE12_APPROVAL_FILE" not in rerun

    approval = Path("/tmp/approval")
    runner = envmod.build_child_env(base, "runner-failure", config, approval_file=approval)
    assert runner["DATABASE_URL"] == FAILURE_URL
    assert runner["STAGE12_APPROVAL_FILE"] == str(approval)
    assert MAIN_URL not in runner.values()
    assert "POSTGRES_PASSWORD" not in runner
    assert "PGPASSWORD" not in runner
    expect_error(
        lambda: envmod.build_child_env(base, "unknown", config),
        "unknown mode",
    )


def test_manifest() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        test_file = base / "test_12_demo.py"
        write_file(test_file, "raise SystemExit(0)\n")
        manifest = base / "stage12_tests.manifest"
        write_file(manifest, "# comment\n\ntest_12_demo.py\n")
        assert envmod.parse_manifest(manifest, base) == ["test_12_demo.py"]

        for text in ("", "# only comments\n", "test_12_demo.py\ntest_12_demo.py\n"):
            write_file(manifest, text)
            expect_error(lambda: envmod.parse_manifest(manifest, base), "manifest")

        for entry in ("../escape.py", "/tmp/escape.py", "test_12_missing.py", "notpython"):
            write_file(manifest, entry + "\n")
            expect_error(lambda: envmod.parse_manifest(manifest, base), "manifest entry")

        link = base / "test_12_link.py"
        os.symlink(test_file, link)
        write_file(manifest, "test_12_link.py\n")
        expect_error(lambda: envmod.parse_manifest(manifest, base), "manifest symlink")


def test_compose() -> None:
    compose = ROOT / "docker-compose.stage12-test.yml"
    envmod.validate_compose_file(compose)
    raw = compose.read_text(encoding="utf-8")
    container_line = "    container_name: nms-db-stage12-test\n"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "compose.yml"
        variants = (
            raw.replace(
                'POSTGRES_USER: "${POSTGRES_USER:?set POSTGRES_USER}"',
                'POSTGRES_USER: "${POSTGRES_USER:-nms}"',
            ),
            raw.replace('"127.0.0.1:55436:5432"', '"0.0.0.0:55436:5432"'),
            raw.replace(
                'POSTGRES_DB: "${POSTGRES_DB:?set POSTGRES_DB}"',
                'POSTGRES_DB: "nms_stage12_test"',
            ),
            raw.replace(container_line, container_line + "    privileged: true\n"),
            raw.replace(
                container_line,
                container_line + "    cap_add:\n      - SYS_ADMIN\n",
            ),
            raw.replace(
                container_line,
                container_line + "    cap_drop:\n      - ALL\n",
            ),
            raw.replace(container_line, container_line + '    pid: "host"\n'),
            raw.replace(container_line, container_line + '    ipc: "host"\n'),
            raw.replace(container_line, container_line + '    uts: "host"\n'),
            raw.replace(container_line, container_line + "    network_mode: host\n"),
            raw.replace(container_line, container_line + "    userns_mode: host\n"),
            raw.replace(
                container_line,
                container_line + '    command: ["sh", "-c", "true"]\n',
            ),
            raw.replace(
                container_line,
                container_line + '    entrypoint: ["/bin/sh"]\n',
            ),
            raw.replace(
                container_line,
                container_line + '    user: "0:0"\n',
            ),
            raw.replace(
                container_line,
                container_line + "    security_opt:\n      - seccomp:unconfined\n",
            ),
            raw.replace(
                container_line,
                container_line + "    sysctls:\n      net.ipv4.ip_forward: 1\n",
            ),
            raw.replace(
                container_line,
                container_line + '    extra_hosts:\n      - "example.test:127.0.0.1"\n',
            ),
            raw.replace(
                container_line,
                container_line + "    devices:\n      - /dev/null:/dev/null\n",
            ),
            raw.replace(
                container_line,
                container_line + "    deploy:\n      replicas: 2\n",
            ),
            raw.replace(
                container_line,
                container_line + "    profiles:\n      - stage12\n",
            ),
            raw.replace(
                container_line,
                container_line + "    depends_on:\n      - other\n",
            ),
            raw.replace(
                '      TIMESCALEDB_TELEMETRY: "off"\n',
                '      TIMESCALEDB_TELEMETRY: "off"\n'
                '      POSTGRES_HOST_AUTH_METHOD: "trust"\n',
            ),
            raw.replace('    restart: "no"\n', '    restart: "always"\n'),
            raw.replace("    tmpfs:\n      - /tmp\n", "    tmpfs:\n      - /var/run\n"),
            raw.replace("      interval: 5s", "      interval: 60s"),
            raw.replace("\nvolumes:", "\n  extra-stage12:\n    image: busybox\nvolumes:"),
            raw.replace(
                "volumes:\n  pgdata-stage12-test:",
                "networks:\n  default:\n    driver: bridge\nvolumes:\n  pgdata-stage12-test:",
            ),
            raw.replace(
                "      - pgdata-stage12-test:/var/lib/postgresql/data\n",
                "      - pgdata-stage12-test:/var/lib/postgresql/data\n"
                "      - /etc:/host-etc\n",
            ),
            raw.replace(
                "  pgdata-stage12-test:\n    name: nms-pgdata-stage12-test\n",
                "  pgdata-stage12-test:\n    driver: local\n"
                "    name: nms-pgdata-stage12-test\n",
            ),
            raw.replace("name: nms-stage12-test", "include:\n  - other.yml\nname: nms-stage12-test"),
            raw.replace('    restart: "no"\n', '    restart: "no"\n    restart: "always"\n'),
            raw.replace("name: nms-stage12-test\n", "x: &anchor 1\nname: nms-stage12-test\n"),
        )
        for variant in variants:
            assert variant != raw
            write_file(path, variant, 0o644)
            expect_error(lambda: envmod.validate_compose_file(path), "compose variant")


def test_fingerprint_helpers() -> None:
    first = fp.FingerprintHasher()
    first.section("a")
    first.row(("x", 1, None))
    second = fp.FingerprintHasher()
    second.section("a")
    second.row(("x", 1, None))
    assert first.hexdigest() == second.hexdigest()
    assert len(first.hexdigest()) == 64

    different = fp.FingerprintHasher()
    different.section("a")
    different.row(("x", 2, None))
    assert different.hexdigest() != first.hexdigest()

    boundary_a = fp.FingerprintHasher()
    boundary_a.row(("ab", "c"))
    boundary_b = fp.FingerprintHasher()
    boundary_b.row(("a", "bc"))
    assert boundary_a.hexdigest() != boundary_b.hexdigest()

    digest = first.hexdigest()
    fp.compare_fingerprints(digest, digest)
    expect_error(lambda: fp.compare_fingerprints(digest, different.hexdigest()), "digest mismatch")
    expect_error(lambda: fp.compare_fingerprints(None, digest), "missing before")
    expect_error(lambda: fp.compare_fingerprints(digest, None), "missing after")
    expect_error(lambda: fp.compare_fingerprints("x" * 64, digest), "invalid digest")


def test_timeout_handling() -> None:
    import stage12_suite as suitemod

    quick = suitemod.run_bounded(
        [sys.executable, "-c", "raise SystemExit(0)"],
        env={},
        timeout=30,
        capture=True,
    )
    assert quick.timed_out is False
    assert quick.spawn_failed is False
    assert quick.returncode == 0

    missing = suitemod.run_bounded(
        ["/nonexistent/stage12-child"],
        env={},
        timeout=5,
        capture=True,
    )
    assert missing.spawn_failed is True
    assert missing.timed_out is False

    started = time.monotonic()
    timed = suitemod.run_bounded(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env={},
        timeout=1,
        capture=True,
    )
    elapsed = time.monotonic() - started
    assert timed.timed_out is True
    assert timed.returncode is not None
    assert elapsed < 30


def test_docker_absence_classifier_model() -> None:
    """Simulation/model of docker_resource_exists(); the preflight is never executed."""
    preflight_text = (ROOT / "db" / "scripts" / "stage12-preflight.sh").read_text(encoding="utf-8")
    start = preflight_text.index("docker_resource_exists() {")
    fn = preflight_text[start : preflight_text.index("\n}", start)]
    assert "${out,,}" in fn, "classifier must lowercase inspect output"
    assert '"No such' not in fn, "classifier must not match capitalized absence messages"
    assert '[ "$rc" -eq 1 ]' in fn, "classifier must gate absence on exit status 1"
    normalize_at = fn.index("${out,,}")
    lines = fn.splitlines()
    kind_patterns: dict[str, list[str]] = {}
    for kind in ("container", "volume", "network"):
        idx = next(i for i, line in enumerate(lines) if line.strip() == f"{kind})")
        end = next(j for j in range(idx, len(lines)) if "return 1" in lines[j])
        block = "\n".join(lines[idx : end + 1])
        kind_patterns[kind] = re.findall(r'\*"([^"]+)"\*', block)
        assert kind_patterns[kind], f"missing {kind} absence patterns"
        assert all(p == p.lower() for p in kind_patterns[kind])
        for pattern in kind_patterns[kind]:
            assert fn.index(f'"{pattern}"') > normalize_at, "matching precedes normalization"

    def classify(kind: str, rc: int, output: str) -> str:
        if rc == 0:
            return "exists"
        if rc == 1 and any(p in output.lower() for p in kind_patterns[kind]):
            return "absent"
        return "error"

    assert classify("volume", 0, "") == "exists"
    assert classify("volume", 1, "Error response from daemon: get nms-pgdata-stage12-test: no such volume") == "absent"
    assert classify("volume", 1, "Error: No such volume: nms-pgdata-stage12-test") == "absent"
    assert classify("container", 1, "Error: No such container: nms-db-stage12-test") == "absent"
    assert classify("network", 1, "network nms-stage12-test not found") == "absent"
    assert classify("volume", 1, "permission denied while trying to connect to the Docker daemon socket") == "error"
    assert classify("volume", 1, "Error response from daemon: context deadline exceeded") == "error"
    assert classify("volume", 2, "no such volume") == "error"
    assert classify("volume", 125, "no such volume") == "error"


def test_live_db_checks() -> None:
    assert quiet_main(["--check-live-db"]) == 2
    assert quiet_main(["--check-live-db", "nms_test"]) == 2
    assert quiet_main(["--check-live-db", envmod.EXPECTED_DB, "extra"]) == 2

    approved = {
        "PGHOST": "127.0.0.1",
        "PGPORT": envmod.EXPECTED_PORT,
        "PGDATABASE": envmod.EXPECTED_DB,
        "PGUSER": "nms",
        "PGPASSWORD": PASSWORD,
    }
    with mock.patch.dict(os.environ, {**approved, "PGHOST": "db.example.test"}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2
    with mock.patch.dict(os.environ, {**approved, "PGPORT": "5432"}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2
    with mock.patch.dict(os.environ, {**approved, "PGDATABASE": envmod.FAILURE_DB}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2
    with mock.patch.dict(os.environ, {**approved, "PGUSER": ""}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2
    with mock.patch.dict(os.environ, {**approved, "PGCONNECT_TIMEOUT": "abc"}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2
    with mock.patch.dict(os.environ, {**approved, "PGCONNECT_TIMEOUT": "600"}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2
    with mock.patch.dict(os.environ, {**approved, "PGHOSTADDR": "127.0.0.1"}, clear=True):
        assert quiet_main(["--check-live-db", envmod.EXPECTED_DB]) == 2

    def fake_psycopg():
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        cursor = mock.MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchone.return_value = (
            f"{envmod.EXPECTED_DB}|{envmod.EXPECTED_PORT}",
        )
        conn.cursor.return_value = cursor
        module = mock.MagicMock()
        module.connect.return_value = conn
        return module

    with tempfile.TemporaryDirectory() as tmp:
        passfile = Path(tmp) / "pgpass"
        write_file(passfile, "localhost:55436:nms_stage12_test:nms:secret\n")

        module = fake_psycopg()
        with mock.patch.dict(
            os.environ,
            {**approved, "PGPASSFILE": str(passfile)},
            clear=True,
        ), mock.patch.dict(sys.modules, {"psycopg": module}):
            ident = envmod.check_live_db(envmod.EXPECTED_DB)
            assert "PGPASSWORD" not in os.environ
        assert ident == f"{envmod.EXPECTED_DB}|{envmod.EXPECTED_PORT}"
        kwargs = module.connect.call_args.kwargs
        assert kwargs["passfile"] == str(passfile)
        assert "password" not in kwargs

        module = fake_psycopg()
        with mock.patch.dict(os.environ, approved, clear=True), mock.patch.dict(
            sys.modules, {"psycopg": module}
        ):
            envmod.check_live_db(envmod.EXPECTED_DB)
        kwargs = module.connect.call_args.kwargs
        assert kwargs["password"] == PASSWORD
        assert "passfile" not in kwargs

        write_file(passfile, "unsafe\n", 0o644)
        with mock.patch.dict(
            os.environ,
            {**approved, "PGPASSFILE": str(passfile)},
            clear=True,
        ), mock.patch.dict(sys.modules, {"psycopg": fake_psycopg()}):
            expect_error(
                lambda: envmod.check_live_db(envmod.EXPECTED_DB),
                "passfile mode",
            )

        missing = Path(tmp) / "missing"
        with mock.patch.dict(
            os.environ,
            {**approved, "PGPASSFILE": str(missing)},
            clear=True,
        ), mock.patch.dict(sys.modules, {"psycopg": fake_psycopg()}):
            expect_error(
                lambda: envmod.check_live_db(envmod.EXPECTED_DB),
                "missing passfile",
            )

        with mock.patch.dict(
            os.environ,
            {**approved, "PGPASSFILE": "relative-pgpass"},
            clear=True,
        ), mock.patch.dict(sys.modules, {"psycopg": fake_psycopg()}):
            expect_error(
                lambda: envmod.check_live_db(envmod.EXPECTED_DB),
                "relative passfile",
            )


def test_job_matching_helpers() -> None:
    view_key = ("public", "metric_if_5m_v1")
    mat_key = ("_timescaledb_internal", "_materialized_hypertable_21")
    assert job_matching.catalog_job_keys(*view_key, *mat_key) == (view_key, mat_key)
    assert job_matching.job_matches_view(*mat_key, *view_key, *mat_key)
    assert not job_matching.job_matches_view(
        "_timescaledb_internal", "_materialized_hypertable_22",
        *view_key, *mat_key,
    )
    assert job_matching.retention_components_match(
        "metric_if_5m_v1",
        (0, 0, 90, 0, 0, 0),
    )
    assert job_matching.retention_components_match(
        "metric_if_1h_v1",
        {"year": 1, "month": 0, "day": 0, "hour": 0, "minute": 0, "second": 0},
    )
    assert not job_matching.retention_components_match(
        "metric_if_1h_v1", (0, 0, 365, 0, 0, 0)
    )
    assert not job_matching.retention_components_match(
        "metric_if_5m_v1", (0, 0, 90, 0, 0)
    )
    component_sql = job_matching.retention_component_sql("drop_after")
    for part in job_matching.RETENTION_COMPONENT_NAMES:
        assert f"EXTRACT({part.upper()} FROM drop_after)" in component_sql


def test_migration_12_source() -> None:
    path = ROOT / "db" / "migrations" / "12_aggregates.sql"
    text = path.read_text(encoding="utf-8")
    flat = re.sub(r"\s+", " ", text)
    sql_only = re.sub(r"--[^\n]*", "", text)
    views = (
        "metric_if_5m_v1", "metric_host_5m_v1", "metric_sensor_5m_v1",
        "metric_if_1h_v1", "metric_host_1h_v1", "metric_sensor_1h_v1",
    )
    for view in views:
        assert f"CREATE MATERIALIZED VIEW IF NOT EXISTS public.{view}" in text, view
        assert f"public.{view}" in text
    assert text.count("WITH NO DATA") >= 6
    assert "add_continuous_aggregate_policy(" not in text
    assert "refresh_continuous_aggregate(" not in text
    for statement in ("COMMIT;", "ROLLBACK;", "BEGIN;"):
        assert statement not in text, statement

    for name in ("if", "host", "sensor"):
        assert f"FROM public.metric_{name}_5m_v1" in text, name
    assert "FROM public.metric_if\n" in text
    assert "FROM public.metric_host\n" in text
    assert "FROM public.metric_sensor\n" in text

    assert text.count("DISABLE ROW LEVEL SECURITY") == 3
    assert text.count("ENABLE ROW LEVEL SECURITY") >= 3
    assert "public.metric_aggregate_checkpoints" in text
    assert "metric_counter_rate" in text
    assert "uptime_discontinuity" in text
    assert "ambiguous_wrap" in text
    assert "confirmed_reboot" not in sql_only.lower()
    assert "bytes_to_bits" not in sql_only.lower()
    assert text.count("SECURITY DEFINER") >= 7
    assert "timescaledb.materialized_only = true" in flat
    assert "AND materialized_only;" in flat
    assert "v <> cardinality(a_views)" in flat
    assert "'timescaledb.materialized_only=true' = ANY (c.reloptions)" not in flat
    assert "ALTER DEFAULT PRIVILEGES" not in sql_only
    assert "CREATE INDEX" not in sql_only
    assert "REVOKE ALL ON public.metric_if_5m_v1" in flat
    assert "CREATE ROLE app_tenant_cagg_owner" in flat
    assert "CONNECTION LIMIT 0" in flat
    assert "PASSWORD NULL" in flat
    assert "NOSUPERUSER" in flat
    assert "NOCREATEDB" in flat
    assert "NOCREATEROLE" in flat
    assert "NOREPLICATION" in flat
    assert "NOBYPASSRLS" in flat
    assert "NOINHERIT" in flat
    assert "REVOKE app_tenant_owner, app_role, svc_ingest, nms_auth, nms_api, nms_worker" in flat
    assert "ALTER MATERIALIZED VIEW public.metric_if_5m_v1 OWNER TO app_tenant_cagg_owner" in flat
    assert "ALTER MATERIALIZED VIEW public.metric_if_5m_v1 OWNER TO app_tenant_owner" not in flat
    assert "GRANT SELECT ON public.metric_if, public.metric_host, public.metric_sensor" in flat
    assert "CREATE POLICY %I ON public.%I FOR SELECT TO app_tenant_cagg_owner USING (true)" in flat
    assert "GRANT SELECT, INSERT ON public.metric_aggregate_checkpoints TO app_tenant_cagg_owner" in flat
    assert "GRANT SELECT ON %I.%I TO app_tenant_owner" not in text
    assert "owner::text = 'app_tenant_cagg_owner'" in flat
    assert "j.hypertable_name::text = v_name" in flat
    assert "j.hypertable_name::text = v_mat_name" in flat
    assert "ca.materialization_hypertable_schema" in flat
    assert "ca.materialization_hypertable_name" in flat
    for part in job_matching.RETENTION_COMPONENT_NAMES:
        assert f"EXTRACT({part.upper()} FROM v_drop_after)" in flat, part
    assert "IF v_jobs <> 1" in flat
    assert "IF v_owned_jobs <> 1" in flat
    assert "metric_if_counter_rate_query" in text
    assert "TO app_tenant_owner, app_role;" in text
    assert "TO app_role, svc_ingest;" not in text
    assert "FROM pg_default_acl d" in flat
    assert "JOIN pg_namespace n ON n.oid = d.defaclnamespace" in flat
    assert "aclexplode(d.defaclacl)" in flat
    assert "n.nspname = '_timescaledb_internal'" in flat
    assert "acl.grantee = 0" in flat
    assert "rolname IN ('app_role','svc_ingest','nms_auth')" in flat
    assert "defaclnamespace = 0" not in flat


def test_stage12_operations_source() -> None:
    refresh_sh = (ROOT / "db" / "scripts" / "stage12-refresh-policies.sh").read_text(encoding="utf-8")
    refresh_sql = (ROOT / "db" / "scripts" / "stage12-refresh-policies.sql").read_text(encoding="utf-8")
    backfill = (ROOT / "db" / "scripts" / "stage12-backfill.sh").read_text(encoding="utf-8")
    refresh_flat = re.sub(r"\s+", " ", refresh_sql)

    assert "--five-start-offset" in refresh_sh
    assert "--hour-schedule" in refresh_sh
    assert "--retention-margin" in refresh_sh
    assert "retention_margin" in refresh_sh
    assert "BEGIN;" not in refresh_sql
    assert "COMMIT;" not in refresh_sql
    assert refresh_sql.count("add_continuous_aggregate_policy(") == 6
    assert "SET ROLE app_tenant_cagg_owner;" in refresh_sql
    assert "SET ROLE app_tenant_owner;" not in refresh_sql
    assert "app_tenant_cagg_owner" in refresh_sql
    assert "AND ca.materialized_only;" in refresh_flat
    assert "'timescaledb.materialized_only=true' = ANY (c.reloptions)" not in refresh_flat
    assert "v_role.rolcanlogin" in refresh_sql
    assert "NOT v_role.rolbypassrls" in refresh_sql
    assert "NOT v_role.rolinherit" in refresh_sql
    assert "v_role.rolconnlimit = 0" in refresh_sql
    assert "if_not_exists => TRUE" in refresh_sql
    assert "j.owner" in refresh_sql and "v_owner" in refresh_sql
    assert "j.owner::text = 'app_tenant_cagg_owner'" in refresh_sql
    assert "v_margin <= interval '0'" in refresh_sql
    assert "_stage12_margin" in refresh_sql
    assert "VALUES (:'retention_margin'::interval)" in refresh_sql
    assert "v_margin >= interval '14 days'" in refresh_sql
    assert "v_margin >= interval '90 days'" in refresh_sql
    assert "start_offset + v_margin > interval '14 days'" in refresh_flat
    assert "start_offset + v_margin > interval '90 days'" in refresh_flat
    assert "pg_try_advisory_lock(hashtext('nms-stage12-refresh-policies'))" in refresh_sql
    assert "pg_advisory_unlock(hashtext('nms-stage12-refresh-policies'))" in refresh_sql
    assert "_stage12_preexisting_views" in refresh_sql
    assert "_stage12_cagg_targets" in refresh_sql
    assert "j.hypertable_name::text = t.view_relname::text" in refresh_flat
    assert "j.hypertable_name::text = t.mat_name::text" in refresh_flat
    assert "ca.materialization_hypertable_schema" in refresh_flat
    assert "ca.materialization_hypertable_name" in refresh_flat
    assert "_stage12_registration_status" in refresh_sql
    assert "partial registration" in refresh_sql
    assert "pre-existing jobs were not modified" in refresh_sql
    assert "ON_ERROR_STOP off" in refresh_sql
    assert "STAGE12_REFRESH_POLICY_TEST_MODE" in refresh_sh
    assert "STAGE12_REFRESH_POLICY_FAULT_VIEW" in refresh_sh
    assert "fault injection is test-only" in refresh_sh
    assert "_stage12_skip_fault" in refresh_sql
    assert "test-only injected refresh-policy failure" in refresh_sql
    assert refresh_sql.count("test-only injected refresh-policy failure") == 6
    assert "stage12_policy_locked" in refresh_sql
    assert refresh_sql.index("_stage12_preexisting_views") < refresh_sql.index("SET ROLE app_tenant_cagg_owner")
    assert refresh_sql.index("fault_view") < refresh_sql.index("SET ROLE app_tenant_cagg_owner")

    assert "--tier" in backfill
    assert "--five-batch" in backfill
    assert "--hour-batch" in backfill
    assert "--max-operations" in backfill
    assert "--statement-timeout" in backfill
    assert "--retention-margin" in backfill
    assert "pg_try_advisory_lock" in backfill
    assert "pg_advisory_lock(" not in backfill
    assert "pg_advisory_unlock" in backfill
    assert "stage12_locked" in backfill
    assert "stage12_overlap" in backfill
    assert "SET ROLE app_tenant_cagg_owner;" in backfill
    assert "SET ROLE app_tenant_owner;" not in backfill
    assert "metric_aggregate_checkpoints" in backfill
    assert "refresh_continuous_aggregate" in backfill
    assert "BEGIN;" not in backfill
    assert "mod(" in backfill
    assert "statement_timeout = :'statement_timeout'" in backfill
    assert ":'statement_timeout'::interval > interval '0'" in backfill
    assert "hard_max_operations" in backfill
    assert "operation budget exceeded" in backfill
    assert "structural operation ceiling exceeded" in backfill
    assert "current UTC hour" in backfill
    assert "checkpoint drift/overlap" in backfill
    assert "5-minute coverage incomplete" in backfill
    assert backfill.index("metric_if_5m_v1") < backfill.index("metric_if_1h_v1")
    assert "stage12_covered" in backfill
    assert "generate_ranges()" in backfill
    assert "expected_range_count()" in backfill
    assert "check_range_file()" in backfill
    assert "load_ranges()" in backfill
    assert "range generator failed" in backfill
    assert "expected range count failed" in backfill
    assert "produced malformed output" in backfill
    assert "wc -l" in backfill
    assert "to_char(g AT TIME ZONE 'UTC'" in backfill
    assert 'YYYY-MM-DD\\"T\\"HH24:MI:SS\\"Z\\"' in backfill
    assert "RANGE_TMP_FILES" in backfill
    assert "cleanup_temps" in backfill
    assert "mktemp \"$ROOT/.tmp-nms-stage12-$label-ranges-XXXXXX\"" in backfill
    assert "< <(" not in backfill, "range generation still uses process substitution"
    assert "mapfile -t FIVE_RANGES < \"$out_file\"" in backfill
    assert "mapfile -t HOUR_RANGES < \"$out_file\"" in backfill
    assert "stage12_source_aligned" in backfill
    assert "stage12_source_no_overlap" in backfill
    assert "stage12_target_aligned" in backfill
    assert "5-minute checkpoint misaligned" in backfill
    assert "5-minute checkpoint overlap" in backfill
    assert "hourly checkpoint misaligned" in backfill
    assert "stage12_source_data_present" in backfill
    assert "5-minute materialized data missing" in backfill
    assert "public.$raw_table" in backfill
    assert "public.$source_aggregate" in backfill
    assert "time_bucket(interval '5 minutes', r.time)" in backfill
    assert "IS NOT DISTINCT FROM wanted" in backfill
    assert "mod(extract(epoch FROM c.range_start)::bigint, 300)" in backfill
    assert "mod(extract(epoch FROM c.range_start)::bigint, 3600)" in backfill
    assert "[0-9]+)?(Z|[+-][0-9]{2}(:?[0-9]{2})?)$" in backfill

    evidence = (ROOT / "docs" / "STAGE_12_VERIFICATION_EVIDENCE.md").read_text(encoding="utf-8")
    assert "UNPOPULATED — NO VERIFICATION EXECUTED" in evidence
    for field in (
        "Refresh-policy partial-registration report and recovery",
        "Refresh-policy concurrent-registration lock",
        "Backfill range producer exit/count/malformed-output refusal",
        "Backfill source align/overlap/gap and target alignment checks",
        "Input/timeout refusal before mutation",
        "Resume evidence showing that a missing source checkpoint",
    ):
        assert field in evidence, field


def test_stage12_control_seals_inputs_and_uses_safe_path() -> None:
    control_source = (ROOT / "scripts" / "stage12-test-up.sh").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        for path in (
            root / "scripts",
            root / "db" / "tests",
            root / "db" / "scripts",
            root / "bin",
            root / "malicious-bin",
        ):
            path.mkdir(parents=True, exist_ok=True)

        old_safe_path = 'SAFE_PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"'
        assert old_safe_path in control_source
        new_safe_path = (
            f'SAFE_PATH="{root / "bin"}:/usr/local/sbin:/usr/local/bin:'
            '/usr/sbin:/usr/bin:/sbin:/bin"'
        )
        script = root / "scripts" / "stage12-test-up.sh"
        write_file(script, control_source.replace(old_safe_path, new_safe_path), 0o755)

        env_path = root / ".env.stage12-test"
        compose_path = root / "docker-compose.stage12-test.yml"
        env_text = "\n".join(
            (
                "POSTGRES_USER=nms",
                "POSTGRES_PASSWORD=A1b2C3d4E5f6G7h8",
                "POSTGRES_DB=nms_stage12_test",
                "STAGE12_POSTGRES_PORT=55436",
                "STAGE12_EXPECTED_DB=nms_stage12_test",
                "STAGE12_EXPECTED_PORT=55436",
                "STAGE12_EXPECTED_PROJECT=nms-stage12-test",
                "STAGE12_EXPECTED_SERVICE=db-stage12-test",
                "STAGE12_EXPECTED_CONTAINER=nms-db-stage12-test",
                "STAGE12_EXPECTED_VOLUME=nms-pgdata-stage12-test",
                "STAGE12_EXPECTED_VOLUME_LABEL=pgdata-stage12-test",
                "STAGE12_EXPECTED_IMAGE=timescale/timescaledb:2.15.3-pg16",
                "DATABASE_URL=postgresql://nms:A1b2C3d4E5f6G7h8@localhost:55436/nms_stage12_test",
                "STAGE12_RUNNER_FAILURE_DATABASE_URL=postgresql://nms:A1b2C3d4E5f6G7h8@localhost:55436/nms_stage12_test_runner_fail",
            )
        ) + "\n"
        write_file(env_path, env_text, 0o600)
        write_file(compose_path, "name: nms-stage12-test\n", 0o644)
        write_file(root / "db" / "tests" / "safe_input.py", "", 0o644)
        write_file(root / "db" / "tests" / "stage12_env.py", "", 0o644)

        write_file(
            root / "db" / "scripts" / "stage12-preflight.sh",
            """#!/usr/bin/env bash
printf 'preflight %s\\n' "$*" >> "$CONTROL_LOG"
if [ "${SWAP_ORIGINALS:-}" = "1" ]; then
  printf 'POSTGRES_PASSWORD=malicious\\n' > "$FIXTURE_ROOT/.env.stage12-test"
  printf 'evil: true\\n' > "$FIXTURE_ROOT/docker-compose.stage12-test.yml"
fi
exit 0
""",
            0o755,
        )
        write_file(
            root / "bin" / "python3",
            """#!/usr/bin/env bash
printf 'python3 %s\\n' "$*" >> "$CONTROL_LOG"
[ "$1" = "-B" ] && shift
script="$1"
shift
case "$script" in
  */safe_input.py)
    [ "${1:-}" = "copy" ] || exit 0
    shift
    while [ "$#" -gt 0 ]; do
      case "$1" in
        --env) env_path="$2"; shift 2 ;;
        --compose) compose_path="$2"; shift 2 ;;
        --out-dir) out_dir="$2"; shift 2 ;;
        *) shift ;;
      esac
    done
    cp -- "$env_path" "$out_dir/env"
    cp -- "$compose_path" "$out_dir/compose.yml"
    chmod 600 -- "$out_dir/env" "$out_dir/compose.yml"
    ;;
esac
exit 0
""",
            0o755,
        )
        write_file(
            root / "bin" / "docker",
            """#!/usr/bin/env bash
printf 'docker %s\\n' "$*" >> "$CONTROL_LOG"
env_path=""
compose_path=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --env-file) env_path="$2"; shift 2 ;;
    -f) compose_path="$2"; shift 2 ;;
    *) shift ;;
  esac
done
if [ -n "$env_path" ]; then
  printf 'ENV_CONTENT\\n' >> "$DOCKER_CAPTURE"
  cat -- "$env_path" >> "$DOCKER_CAPTURE"
fi
if [ -n "$compose_path" ]; then
  printf 'COMPOSE_CONTENT\\n' >> "$DOCKER_CAPTURE"
  cat -- "$compose_path" >> "$DOCKER_CAPTURE"
fi
exit "${FAKE_DOCKER_EXIT:-0}"
""",
            0o755,
        )
        marker = root / "malicious.marker"
        write_file(
            root / "malicious-bin" / "docker",
            """#!/usr/bin/env bash
printf 'malicious' > "$MALICIOUS_MARKER"
exit 99
""",
            0o755,
        )

        control_log = root / "control.log"
        capture = root / "capture"
        run_env = os.environ.copy()
        run_env.update(
            {
                "PATH": f"{root / 'malicious-bin'}:/usr/local/sbin:/usr/local/bin:"
                "/usr/sbin:/usr/bin:/sbin:/bin",
                "CONTROL_LOG": str(control_log),
                "DOCKER_CAPTURE": str(capture),
                "FIXTURE_ROOT": str(root),
                "MALICIOUS_MARKER": str(marker),
                "SWAP_ORIGINALS": "1",
            }
        )

        result = subprocess.run(
            [str(script), "init"],
            cwd=root,
            env=run_env,
            text=True,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        log_text = control_log.read_text(encoding="utf-8")
        sealed = re.search(r"docker compose --env-file (\S+)", log_text)
        assert sealed, log_text
        assert ".stage12-inputs-" in sealed.group(1), log_text
        assert f"--env-file {env_path}" not in log_text
        assert f"-f {compose_path}" not in log_text
        assert not marker.exists(), "untrusted PATH executable was used"

        captured = capture.read_text(encoding="utf-8")
        assert "POSTGRES_PASSWORD=A1b2C3d4E5f6G7h8" in captured
        assert "POSTGRES_PASSWORD=malicious" not in captured
        assert "name: nms-stage12-test" in captured
        assert "evil: true" not in captured
        assert env_path.read_text(encoding="utf-8").startswith(
            "POSTGRES_PASSWORD=malicious"
        )
        assert not list(root.glob(".stage12-inputs-*"))

        write_file(env_path, env_text, 0o600)
        write_file(compose_path, "name: nms-stage12-test\n", 0o644)
        run_env.pop("SWAP_ORIGINALS", None)
        run_env["FAKE_DOCKER_EXIT"] = "7"
        result = subprocess.run(
            [str(script), "down"],
            cwd=root,
            env=run_env,
            text=True,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 7, result.stderr
        assert not list(root.glob(".stage12-inputs-*"))


def test_stage12_preflight_denylist_covers_gate2_resources() -> None:
    preflight = (ROOT / "db" / "scripts" / "stage12-preflight.sh").read_text(
        encoding="utf-8"
    )
    match = re.search(r"^DENY_RE='([^']+)'$", preflight, re.MULTILINE)
    assert match, "Stage 12 denylist missing"
    pattern = match.group(1)
    for token in (
        "nms-s12gate2",
        "nms-s12gate2_default",
        "nms-db-s12gate2",
        "nms-pgdata-s12gate2",
        "nms_s12gate2",
        "nms_s12gate2_default",
        "nms-stage12-probe_default",
        "nms-stage11-test_default",
        "docker-compose.s12gate2.yml",
        "55437",
    ):
        assert re.search(pattern, f"prefix {token} suffix"), token
    for token in (
        "nms-stage12-test",
        "nms-stage12-test_default",
        "nms-db-stage12-test",
        "nms-pgdata-stage12-test",
        "nms_stage12_test",
        "nms_stage12_test_runner_fail",
        "55436",
    ):
        assert not re.search(pattern, f"prefix {token} suffix"), token

    assert preflight.index('scan_denylist "$ENV_FILE"') < preflight.index(
        "command -v docker"
    )
    assert preflight.index('scan_denylist "$COMPOSE_YML"') < preflight.index(
        "command -v docker"
    )

    control = (ROOT / "scripts" / "stage12-test-up.sh").read_text(encoding="utf-8")
    for action in re.finditer(r"strip_docker_env docker compose", control):
        assert control.rfind("stage12-preflight.sh", 0, action.start()) != -1


def test_stage12_guard_scrubs_all_failure_paths() -> None:
    driver = r"""
import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

scenario = sys.argv[1]
guard_path = Path(sys.argv[2])
expected = os.environ["FAKE_EXPECTED_URL"]
failure = os.environ["FAKE_FAILURE_URL"]
secret_keys = (
    "DATABASE_URL",
    "CALLER_DATABASE_URL",
    "STAGE12_MAIN_DATABASE_URL",
    "STAGE12_RUNNER_FAILURE_DATABASE_URL",
    "POSTGRES_PASSWORD",
    "PGPASSWORD",
    "PGPASSFILE",
    "DOCKER_AUTH_CONFIG",
    "COMPOSE_FILE",
)

envmod = types.ModuleType("stage12_env")


class Stage12Error(RuntimeError):
    pass


envmod.Stage12Error = Stage12Error
envmod.VALID_MODES = frozenset({"rerun", "runner-failure"})
envmod.VALID_PHASES = frozenset({"pre", "full"})
envmod.BASE_ENV_KEYS = ("PATH", "HOME")


class Config:
    values = {
        "DATABASE_URL": expected,
        "STAGE12_RUNNER_FAILURE_DATABASE_URL": failure,
    }


envmod.load_env_file = lambda path: {}
envmod.validate_env_values = lambda values: Config()
envmod.resolve_approval_path = lambda path: Path(path)
envmod.validate_approval_file = lambda path: None
sys.modules["stage12_env"] = envmod


class FakeProc:
    def __init__(self):
        self.returncode = 0 if scenario == "success" else 1
        self.pid = 12345

    def poll(self):
        return None if scenario == "timeout" else self.returncode

    def communicate(self, timeout=None):
        if scenario == "timeout":
            raise subprocess.TimeoutExpired("preflight", timeout or 1)
        if scenario == "nonzero":
            return "", (
                "stage12-preflight: refused: safe reason\n"
                "stage12-preflight: refused: DATABASE_URL=" + expected + "\n"
            )
        return "", ""

    def wait(self, timeout=None):
        return 0


def fake_popen(*args, **kwargs):
    if scenario == "oserror":
        raise OSError("exec failed")
    if scenario == "conflict":
        raise AssertionError("Popen called for conflict")
    return FakeProc()


os.killpg = lambda *args, **kwargs: None
subprocess.Popen = fake_popen
spec = importlib.util.spec_from_file_location("stage12_guard_under_test", guard_path)
module = importlib.util.module_from_spec(spec)
sys.modules["stage12_guard_under_test"] = module
error = ""
try:
    spec.loader.exec_module(module)
except BaseException as exc:
    error = type(exc).__name__
left = {key: key in os.environ for key in secret_keys}
print(json.dumps({"error": error, "left": left, "db": os.environ.get("DATABASE_URL") == expected}))
"""
    with tempfile.TemporaryDirectory() as tmp:
        driver_path = Path(tmp) / "guard_driver.py"
        write_file(driver_path, driver, 0o600)
        guard_path = ROOT / "db" / "tests" / "stage12_guard.py"
        wrong_url = (
            f"postgresql://nms:{PASSWORD}@localhost:55436/"
            f"{envmod.EXPECTED_DB}_wrong"
        )
        secret_env = {
            "CALLER_DATABASE_URL": MAIN_URL,
            "STAGE12_MAIN_DATABASE_URL": MAIN_URL,
            "STAGE12_RUNNER_FAILURE_DATABASE_URL": FAILURE_URL,
            "POSTGRES_PASSWORD": PASSWORD,
            "PGPASSWORD": PASSWORD,
            "PGPASSFILE": "/tmp/not-a-real-passfile",
            "DOCKER_AUTH_CONFIG": '{"auths": {}}',
            "COMPOSE_FILE": "/tmp/not-a-real-compose",
        }
        for scenario in ("conflict", "oserror", "timeout", "nonzero", "success"):
            run_env = {
                "PATH": os.environ["PATH"],
                "HOME": os.environ.get("HOME", "/tmp"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "STAGE12_GUARD_MODE": "rerun",
                "FAKE_EXPECTED_URL": MAIN_URL,
                "FAKE_FAILURE_URL": FAILURE_URL,
                **secret_env,
            }
            run_env["DATABASE_URL"] = MAIN_URL if scenario != "conflict" else wrong_url
            result = subprocess.run(
                [sys.executable, "-B", str(driver_path), scenario, str(guard_path)],
                env=run_env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            assert result.returncode == 0
            payload = json.loads(result.stdout)
            if scenario == "success":
                assert payload["error"] == ""
                assert payload["db"] is True
                assert payload["left"]["DATABASE_URL"] is True
                assert not any(
                    value
                    for key, value in payload["left"].items()
                    if key != "DATABASE_URL"
                )
            else:
                assert payload["error"] == "Stage12Error", payload
                assert payload["db"] is False
                assert not any(payload["left"].values()), payload
            assert PASSWORD not in result.stdout + result.stderr
            if scenario == "nonzero":
                assert "stage12-preflight: refused: safe reason" in result.stderr
                assert "database_url=" not in result.stderr.lower()


def test_migration_ledger_fails_closed_with_fake_psql() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        for path in (
            root / "db" / "scripts",
            root / "db" / "tests",
            root / "db" / "migrations",
        ):
            path.mkdir(parents=True, exist_ok=True)

        source = (ROOT / "db" / "scripts" / "migrate.sh").read_text(encoding="utf-8")
        write_file(root / "db" / "scripts" / "migrate.sh", source, 0o755)
        for name in ("safe_input.py", "stage12_passfile.py", "stage12_stale_temps.py"):
            text = (ROOT / "db" / "tests" / name).read_text(encoding="utf-8")
            write_file(root / "db" / "tests" / name, text, 0o644)
        write_file(
            root / "db" / "scripts" / "stage11-preflight.sh",
            "#!/usr/bin/env bash\nexit 0\n",
            0o755,
        )
        wrapper = root / "db" / "scripts" / "psql-docker.sh"
        write_file(
            wrapper,
            """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_PSQL_LOG"
case "$*" in
  *to_regclass*)
    printf '%s\\n' "${FAKE_TABLE_RESULT:-t}"
    exit "${FAKE_TABLE_RC:-0}"
    ;;
  *"SELECT version_num"*)
    printf 'fake psql secret: %s\\n' "${DATABASE_URL:-}" >&2
    exit "${FAKE_LEDGER_RC:-1}"
    ;;
esac
exit 0
""",
            0o755,
        )
        for name in (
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
        ):
            write_file(root / "db" / "migrations" / name, "-- fake\n", 0o644)

        log = root / "psql.log"
        base_env = {
            "PATH": os.environ["PATH"],
            "HOME": os.environ.get("HOME", "/tmp"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "DATABASE_URL": MAIN_URL.replace(
                f":{envmod.EXPECTED_PORT}/", ":55434/"
            ).replace(envmod.EXPECTED_DB, "nms_stage11_test"),
            "PSQL_CMD": str(wrapper),
            "MIGRATIONS_DIR": str(root / "db" / "migrations"),
            "STAGE11_ENV_FILE": str(root / ".env.stage11-test"),
            "FAKE_PSQL_LOG": str(log),
        }
        for label, extra in (
            ("table", {"FAKE_TABLE_RC": "124"}),
            ("ledger", {"FAKE_TABLE_RESULT": "t", "FAKE_LEDGER_RC": "1"}),
        ):
            if log.exists():
                log.unlink()
            run_env = {**base_env, **extra}
            result = subprocess.run(
                [str(root / "db" / "scripts" / "migrate.sh")],
                cwd=root,
                env=run_env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            assert result.returncode != 0, label
            assert "migrate: refused:" in result.stderr, label
            assert "no migrations applied" in result.stderr, label
            assert PASSWORD not in result.stdout + result.stderr, label
            assert "postgresql://" not in result.stdout + result.stderr, label
            psql_log = log.read_text(encoding="utf-8")
            assert "to_regclass" in psql_log, label
            assert " -f " not in psql_log, label
            if label == "table":
                assert "SELECT version_num" not in psql_log, label
            else:
                assert "SELECT version_num" in psql_log, label


def test_stage12_preflight_accepts_sealed_paths() -> None:
    preflight = (ROOT / "db" / "scripts" / "stage12-preflight.sh").read_text(
        encoding="utf-8"
    )
    control = (ROOT / "scripts" / "stage12-test-up.sh").read_text(encoding="utf-8")
    for token in ("--env-file)", "--compose-file)"):
        assert token in preflight
    assert '--env-file "$ENV_SEALED" --compose-file "$COMPOSE_SEALED"' in control


def test_strict_url_source_contract() -> None:
    """Source-contract checks for strict URL and credential-safe psql callers."""
    migrate_statements = shell_code_statements("db/scripts/migrate.sh")
    preflight_statements = shell_code_statements("db/scripts/stage12-preflight.sh")
    migrate = "\n".join(statement for _, statement in migrate_statements)
    preflight = "\n".join(statement for _, statement in preflight_statements)

    strict_call = '"$ROOT/db/scripts/stage12-preflight.sh" --mode rerun --phase full --strict-url'
    assert migrate.count("--strict-url") == 1
    assert any(statement.strip() == strict_call for _, statement in migrate_statements)

    stage11_start = migrate.index('if [ "$TARGET" = "stage11" ]; then')
    stage11_else = migrate.index("\nelse\n", stage11_start)
    strict_at = migrate.index(strict_call)
    assert strict_at > stage11_else
    assert "--strict-url" not in migrate[stage11_start:stage11_else]

    assert any(re.search(r"^\s*STRICT_URL=0\s*$", s) for _, s in preflight_statements)
    assert preflight.count("STRICT_URL=1") == 1
    assert "--strict-url)" in preflight

    capture = 'CALLER_DATABASE_URL="${DATABASE_URL:-}"'
    alias_unset = 'unset CALLER_DATABASE_URL'
    alias_export = 'export -n CALLER_DATABASE_URL'
    unset_marker = 'for v in "${ENV_KEYS[@]}"; do'
    missing = 'if [ "$STRICT_URL" -eq 1 ] && [ -z "$CALLER_DATABASE_URL" ]; then'
    missing_message = 'refuse "DATABASE_URL is not exported; export the validated Stage 12 value before running the migration runner"'
    parse = 'parse_url "$DATABASE_URL" "DATABASE_URL"'
    comparison = 'if [ "$STRICT_URL" -eq 1 ] && [ "$CALLER_DATABASE_URL" != "$DATABASE_URL" ]; then'
    comparison_message = 'refuse "caller DATABASE_URL does not match the validated Stage 12 environment configuration"'

    for token in (capture, alias_unset, alias_export, unset_marker, missing, missing_message, parse, comparison, comparison_message):
        assert any(statement.strip() == token for _, statement in preflight_statements), token
    first_assert = preflight.index("\nassert_no_unsafe_overrides\n")
    assert first_assert < preflight.index(alias_unset) < preflight.index(capture) < preflight.index(alias_export)
    assert preflight.index(capture) < preflight.index(missing) < preflight.index(unset_marker)
    assert preflight.index(parse) < preflight.index(comparison)
    assert 'env "${SECRET_ENV_UNSET[@]}"' in preflight

    message_lines = [
        line
        for line in preflight.splitlines()
        if "DATABASE_URL is not exported" in line
        or "does not match the validated Stage 12 environment configuration" in line
    ]
    assert len(message_lines) == 2
    assert all("$" not in line and "postgresql://" not in line for line in message_lines)

    sums = migrate.index("declare -A SUMS")
    ledger = migrate.index("SELECT version_num, checksum FROM public.schema_migrations")
    apply = migrate.index('psql_bounded -X -w -v ON_ERROR_STOP=1 -f "$TMP"')
    assert strict_at < sums < ledger < apply
    assert "psql_bounded()" in migrate
    assert "--signal=TERM" in migrate
    assert "PSQL_TIMEOUT_SECONDS=900" in migrate
    assert migrate.count("psql_bounded -X -w") == 4
    assert "command -v timeout" in migrate
    assert "to_regclass('public.schema_migrations')" in migrate
    assert "cannot verify the migration ledger" in migrate
    assert "cannot read the migration ledger" in migrate
    assert 'public.schema_migrations" 2>/dev/null || true' not in migrate

    gate = migrate.index("stage12_migration12_approval.py")
    assert gate < strict_at, "migration-12 approval gate must precede the preflight"
    assert '"$PSQL_CMD" "$DATABASE_URL"' not in migrate
    assert any(re.search(r"^\s*umask\s+077\s*$", s) for _, s in migrate_statements)
    assert any(
        "stage12_passfile.py" in statement
        and "--url-stdin" in statement
        and '--out "$PASSFILE"' in statement
        and "--shell" in statement
        for _, statement in migrate_statements
    )
    assert any(re.search(r"^\s*unset\s+DATABASE_URL\s*$", s) for _, s in migrate_statements)
    assert any(re.search(r"^\s*unset\s+STAGE12_MAIN_DATABASE_URL\s*$", s) for _, s in migrate_statements)
    assert any(re.search(r"^\s*unset\s+STAGE12_RUNNER_FAILURE_DATABASE_URL\s*$", s) for _, s in migrate_statements)
    cleanup_url = migrate.index("\nunset DATABASE_URL\n")
    cleanup_main = migrate.index("\nunset STAGE12_MAIN_DATABASE_URL\n")
    cleanup_failure = migrate.index("\nunset STAGE12_RUNNER_FAILURE_DATABASE_URL\n")
    helper_at = migrate.index("stage12_passfile.py")
    assert migrate.index("stage11-preflight.sh") < cleanup_url
    assert strict_at < cleanup_url < cleanup_main < cleanup_failure < helper_at
    assert 'CALLER_DATABASE_URL="${DATABASE_URL:-}"' in migrate
    assert "unset CALLER_DATABASE_URL" in migrate
    assert "export -n CALLER_DATABASE_URL" in migrate

    for path in (
        "db/scripts/migrate.sh",
        "db/scripts/stage12-preflight.sh",
        "db/scripts/stage11-preflight.sh",
    ):
        assert_no_credential_argv_or_output(path)
    # Runner-failure argv exposure remains an explicit residual outside this
    # Stage 12 source-only pass. External psql/Docker error-output exposure
    # also remains unverified.

    assert any(
        re.search(r'^\s*parse_url\s+"\$DATABASE_URL"\s+"DATABASE_URL"\s*$', s)
        for _, s in preflight_statements
    )
    assert any(
        'PGPASSFILE="$PASSFILE"' in s
        for _, s in preflight_statements
    )
    assert not any(
        'PGPASSWORD="$P_PASS"' in s
        for _, s in preflight_statements
    )
    assert any(
        "stage12_passfile.py" in s and "--url-stdin" in s and '--out "$PASSFILE"' in s
        for _, s in preflight_statements
    )
    assert any(
        re.search(r'\bpython3\s+"\$SHARED_VALIDATOR"\s+--check-live-db\s+"\$want_db"', s)
        for _, s in preflight_statements
    )

    for caller in (
        "db/tests/stage12_suite.py",
        "db/tests/stage12_guard.py",
        "scripts/stage12-test-up.sh",
        "db/tests/stage11_regression_suite.sh",
        "db/tests/test_runner.sh",
        "db/tests/test_12_runner_failure.sh",
    ):
        assert "--strict-url" not in shell_code_text(caller), caller

    def assert_credential_safe_caller(path: str) -> None:
        text = shell_code_text(path)

        strict = re.search(
            r'"\$PREFLIGHT"\s+--mode\s+rerun\s+--phase\s+full\s+--strict-url\b',
            text,
        )
        assert strict, f"{path}: preflight does not enforce --strict-url"

        helper = re.search(
            r"^\s*prepare_psql_connection\(\)\s*\{(?P<body>.*?)^\}",
            text,
            re.MULTILINE | re.DOTALL,
        )
        assert helper, f"{path}: prepare_psql_connection helper missing"
        body = helper.group("body")
        assert re.search(r'mktemp\s+"\$ROOT/\.tmp-nms-stage12-pgpass-XXXXXX"', body), (
            f"{path}: helper does not create the expected temporary passfile"
        )
        assert re.search(r'chmod\s+600\s+"\$PGPASSFILE_TMP"', body), (
            f"{path}: helper does not set passfile mode 0600"
        )
        assert re.search(
            r"stat\s+-c\s+'%a'\s+--\s+\"\$PGPASSFILE_TMP\"", body
        ), f"{path}: helper does not verify passfile mode 0600"
        conninfo = re.search(r"make_conninfo\((?P<args>.*?)\)", body, re.DOTALL)
        assert conninfo, f"{path}: helper does not build psycopg conninfo"
        conninfo_args = conninfo.group("args")
        assert "passfile=" in conninfo_args, f"{path}: conninfo does not use a passfile"
        assert "password=" not in conninfo_args, f"{path}: conninfo embeds a password"
        assert re.search(r'PSQL_CONNINFO="\$setup"', body), (
            f"{path}: helper does not publish password-free conninfo"
        )
        assert re.search(r"\bunset\s+DATABASE_URL\b", body), (
            f"{path}: helper does not unset DATABASE_URL"
        )

        trap = re.search(
            r"^trap\s+([A-Za-z_][A-Za-z0-9_]*)\s+EXIT\s*$", text, re.MULTILINE
        )
        assert trap, f"{path}: EXIT cleanup trap missing"
        cleanup_name = trap.group(1)
        cleanup = re.search(
            rf"^{re.escape(cleanup_name)}\(\)\s*\{{(?P<body>.*?)^\}}",
            text,
            re.MULTILINE | re.DOTALL,
        )
        assert cleanup, f"{path}: cleanup function {cleanup_name} missing"
        assert re.search(
            r'rm\s+-f\s+--\s+"\$PGPASSFILE_TMP"', cleanup.group("body")
        ), f"{path}: cleanup does not remove the passfile"

        prepare = re.search(r"^\s*prepare_psql_connection\s*$", text, re.MULTILINE)
        assert prepare, f"{path}: credential helper is not invoked"
        psql_args = re.findall(r'"\$PSQL_CMD"\s+([^\s\\]+)', text)
        assert psql_args, f"{path}: no psql invocations found"
        assert all(arg == '"$PSQL_CONNINFO"' for arg in psql_args), (
            f"{path}: psql does not consistently use password-free conninfo: {psql_args}"
        )
        assert not re.search(r'"\$PSQL_CMD"\s+"\$DATABASE_URL"', text), (
            f"{path}: psql still receives DATABASE_URL directly"
        )
        first_psql = re.search(r'"\$PSQL_CMD"\s+', text)
        assert first_psql, f"{path}: no psql invocation found"
        assert trap.start() < prepare.start(), (
            f"{path}: cleanup trap is installed after credential setup"
        )
        assert strict.start() < prepare.start() < first_psql.start(), (
            f"{path}: preflight, credential setup, and psql order is unsafe"
        )

    for caller in (
        "db/scripts/stage12-refresh-policies.sh",
        "db/scripts/stage12-backfill.sh",
    ):
        assert_credential_safe_caller(caller)


def test_exit_cleanup_status_source_contract() -> None:
    """EXIT cleanup must preserve the original status, including late cleanup."""
    for path, function_name, extra_var in (
        ("db/scripts/migrate.sh", "cleanup_secrets", "TMP"),
        ("db/scripts/stage12-preflight.sh", "cleanup_passfile", None),
    ):
        text = (ROOT / path).read_text(encoding="utf-8")
        cleanup = re.search(
            rf"^{re.escape(function_name)}\(\)\s*\{{(?P<body>.*?)^\}}",
            text,
            re.MULTILINE | re.DOTALL,
        )
        assert cleanup, f"{path}: {function_name} missing"
        body = cleanup.group("body")
        assert body.count("local status=$?") == 1, path
        assert body.count('rm -f -- "$PASSFILE"') == 1, path
        assert body.count("|| true") >= 1, path
        assert body.count('return "$status"') == 1, path
        assert body.index("local status=$?") < body.index('rm -f -- "$PASSFILE"'), path
        assert body.index('rm -f -- "$PASSFILE"') < body.index('return "$status"'), path

        if extra_var:
            assert f'{extra_var}=""' in text, path
            assert f'rm -f -- "${extra_var}"' in body, path
            assert text.count(f"trap {function_name} EXIT") == 2, path
            assert text.rindex(f"trap {function_name} EXIT") > text.index(
                f'{extra_var}="$(mktemp'
            ), path
            assert "trap 'rm -f -- \"$TMP\"; cleanup_secrets' EXIT" not in text, path
        else:
            assert text.count(f"trap {function_name} EXIT") == 1, path

        for signal, code in (("INT", "130"), ("TERM", "143")):
            assert (
                f"trap '{function_name} || true; exit {code}' {signal}" in text
            ), path


def test_test_runner_credential_source_contract() -> None:
    """Source-contract checks for the runner credential and cleanup path."""
    path = "db/tests/test_runner.sh"
    statements = shell_code_statements(path)
    text = "\n".join(statement for _, statement in statements)
    assert_no_credential_argv_or_output(path)

    assert '"$PSQL_CMD" "$DATABASE_URL"' not in text
    assert text.count('"$PSQL_CMD" "$PSQL_CONNINFO"') == 3
    assert 'CALLER_DATABASE_URL="$DATABASE_URL"' in text
    assert "export CALLER_DATABASE_URL" not in text
    assert "export -n CALLER_DATABASE_URL" in text
    assert "unset CALLER_DATABASE_URL" in text
    assert text.index("unset CALLER_DATABASE_URL") < text.index('CALLER_DATABASE_URL="$DATABASE_URL"')
    assert "unset DATABASE_URL" in text
    assert text.count('DATABASE_URL="$CALLER_DATABASE_URL"') == 5

    migrate_lines = [
        statement
        for _, statement in statements
        if '"$ROOT/db/scripts/migrate.sh"' in statement
    ]
    assert len(migrate_lines) == 5
    assert all(
        'DATABASE_URL="$CALLER_DATABASE_URL"' in line for line in migrate_lines
    )
    assert all(
        "STAGE12_MAIN_DATABASE_URL" not in line
        and "STAGE12_RUNNER_FAILURE_DATABASE_URL" not in line
        for line in migrate_lines
    )

    assert 'mktemp "$ROOT/.tmp-nms-stage12-pgpass-XXXXXX"' in text
    assert 'chmod 600 "$PGPASSFILE_TMP"' in text
    assert "python3 -B -" not in text
    assert "STAGE12_PGPASSFILE" not in text
    assert "STAGE12_PASSFILE_DIR" not in text
    assert "export DATABASE_URL=\"$CALLER_DATABASE_URL\"" not in text

    helper = re.search(
        r"^prepare_psql_connection\(\)\s*\{(?P<body>.*?)^\}",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert helper, "prepare_psql_connection helper missing"
    body = helper.group("body")
    assert "stage12_passfile.py" in body
    assert "--url-stdin" in body
    assert "--conninfo" in body
    assert "printf '%s' \"$CALLER_DATABASE_URL\"" in body
    assert "password=" not in body
    assert "PGPASSWORD" not in body
    assert "stat -c '%a' -- \"$PGPASSFILE_TMP\"" in body

    assert re.search(r"^trap\s+cleanup\s+EXIT\s*$", text, re.MULTILINE)
    assert re.search(r"^trap\s+'exit 130'\s+INT\s*$", text, re.MULTILINE)
    assert re.search(r"^trap\s+'exit 143'\s+TERM\s*$", text, re.MULTILINE)
    assert "CLEANUP_DONE=0" in text

    cleanup = re.search(
        r"^cleanup\(\)\s*\{(?P<body>.*?)^\}",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert cleanup, "cleanup function missing"
    cleanup_body = cleanup.group("body")
    assert "local status=$?" in cleanup_body
    assert "CLEANUP_DONE=1" in cleanup_body
    assert "set +e" in cleanup_body
    assert 'rm -f -- "$PGPASSFILE_TMP"' in cleanup_body
    assert 'rm -rf -- "$TMPD"' in cleanup_body
    assert 'rm -rf -- "$TMPB"' in cleanup_body
    assert 'return "$status"' in cleanup_body

    prepare_call = re.search(r"^prepare_psql_connection$", text, re.MULTILINE)
    assert prepare_call, "prepare_psql_connection is not invoked"
    first_psql = re.search(r'"\$PSQL_CMD"\s+"\$PSQL_CONNINFO"', text)
    assert first_psql, "no password-free psql invocation found"
    first_mktemp = re.search(
        r'mktemp\s+"\$ROOT/\.tmp-nms-stage12-pgpass-XXXXXX"', text
    )
    assert first_mktemp, "temporary passfile creation missing"
    cleanup_url = text.index("unset DATABASE_URL")
    cleanup_main = text.index("unset STAGE12_MAIN_DATABASE_URL")
    cleanup_failure = text.index("unset STAGE12_RUNNER_FAILURE_DATABASE_URL")
    cleanup_password = text.index("unset POSTGRES_PASSWORD")
    assert text.index("trap cleanup EXIT") < first_mktemp.start()
    assert text.index("trap cleanup EXIT") < prepare_call.start() < first_psql.start()
    assert text.index("stage11-preflight.sh") < cleanup_url
    assert text.index("stage12-preflight.sh") < cleanup_url
    assert cleanup_url < cleanup_main < cleanup_failure < cleanup_password < prepare_call.start()
    assert text.index("prepare_psql_connection") < first_psql.start()

    assert "broken file rolls back" in text
    assert "resume after broken file succeeds" in text
    assert "does not prove rollback" not in text
    assert "completed rerun after broken file succeeds" not in text
    assert "set -x" not in text
    assert 'echo "$DATABASE_URL"' not in text


def test_shell_logical_statement_joining() -> None:
    text = (
        "first\n"
        'psql "$DATABASE_URL" \\\n'
        '  --command "select 1"\n'
        "\n"
        '# psql "$DATABASE_URL"\n'
        'echo two \\\\\n'
        "second\n"
        'echo three \\\\\\\n'
        "continued\n"
    )
    statements = shell_logical_statements(text)
    assert [number for number, _ in statements] == [1, 2, 6, 7, 8]
    assert statements[1][1].startswith('psql "$DATABASE_URL"')
    assert '--command "select 1"' in statements[1][1]
    assert "second" not in statements[2][1]
    assert "continued" in statements[4][1]
    assert sum('psql "$DATABASE_URL"' in s for _, s in statements) == 1
    assert [token for _, token in shell_url_expansions(statements[1][1])] == [
        "$DATABASE_URL"
    ]
    assert external_command_url_uses(statements[1][1])

    for token in (
        "$DATABASE_URL",
        '"$DATABASE_URL"',
        "${DATABASE_URL}",
        '"${DATABASE_URL}"',
    ):
        joined = shell_logical_statements(
            'psql --command "select 1" \\\n'
            f"  {token}\n"
        )
        assert len(joined) == 1
        assert external_command_url_uses(joined[0][1]) == [
            ("psql", token.strip('"'))
        ]

    quoted = shell_logical_statements(
        "psql '$DATABASE_URL' \\\n"
        "  --command 'select 1'\n"
    )
    assert len(quoted) == 1
    assert not shell_url_expansions(quoted[0][1])
    assert not external_command_url_uses(quoted[0][1])


def test_shell_url_backslash_parity() -> None:
    def tokens(statement: str) -> list[str]:
        return [token for _, token in shell_url_expansions(statement)]

    assert tokens(r'psql "$DATABASE_URL"') == ["$DATABASE_URL"]
    assert tokens(r'psql "\$DATABASE_URL"') == []
    assert tokens(r'psql "\\$DATABASE_URL"') == ["$DATABASE_URL"]
    assert tokens(r'psql "\\\$DATABASE_URL"') == []
    assert tokens(r'psql "${DATABASE_URL}"') == ["${DATABASE_URL}"]
    assert tokens(r'psql "\${DATABASE_URL}"') == []
    assert tokens(r"psql '$DATABASE_URL'") == []
    assert tokens(r'''psql '$DATABASE_URL' "$DATABASE_URL"''') == [
        "$DATABASE_URL"
    ]
    assert tokens(r'''psql "it's $DATABASE_URL"''') == ["$DATABASE_URL"]

    one = 'psql "\\$DATABASE_URL" ' + "\\\n" + '  --command "select 1"\n'
    two = 'psql "\\\\$DATABASE_URL" ' + "\\\n" + '  --command "select 1"\n'
    three = 'psql "\\\\\\$DATABASE_URL" ' + "\\\n" + '  --command "select 1"\n'
    assert not tokens(shell_logical_statements(one)[0][1])
    assert tokens(shell_logical_statements(two)[0][1]) == ["$DATABASE_URL"]
    assert not tokens(shell_logical_statements(three)[0][1])

    quoted = (
        "psql '$DATABASE_URL' " + "\\\n" + "  --command 'select 1'\n"
    )
    assert not tokens(shell_logical_statements(quoted)[0][1])


def test_source_credential_argv_detection() -> None:
    assert external_command_url_uses('psql "$DATABASE_URL"') == [
        ("psql", "$DATABASE_URL")
    ]
    assert external_command_url_uses('"$PSQL_CMD" "$DATABASE_URL"')
    assert external_command_url_uses('db/scripts/migrate.sh "$DATABASE_URL"')
    assert external_command_url_uses('$ROOT/db/scripts/migrate.sh "$DATABASE_URL"')
    assert external_command_url_uses('python3 "$DATABASE_URL"')
    assert external_command_url_uses('docker run "$DATABASE_URL"')
    assert external_command_url_uses('bash "$DATABASE_URL"')
    assert external_command_url_uses('psql "$CALLER_DATABASE_URL"')
    assert not external_command_url_uses('psql "$PSQL_CONNINFO"')
    assert not external_command_url_uses("psql '$DATABASE_URL'")
    assert not external_command_url_uses('echo "$DATABASE_URL"')
    assert not external_command_url_uses('psql --help; echo "$DATABASE_URL"')

    assert output_command_url_uses('echo "$DATABASE_URL"')
    assert output_command_url_uses('echo "a & b $DATABASE_URL"')
    assert output_command_url_uses('printf "%s" "$CALLER_DATABASE_URL"')
    assert output_command_url_uses('VAR=1 echo "$DATABASE_URL"')
    assert not output_command_url_uses('printf "%s" "$PSQL_CONNINFO"')
    assert not output_command_url_uses("echo '$DATABASE_URL'")
    assert not output_command_url_uses('psql "$DATABASE_URL"')
    assert not output_command_url_uses('echo one; psql "$DATABASE_URL"')

    with tempfile.TemporaryDirectory() as tmp:
        sanctioned = Path(tmp) / "sanctioned.sh"
        sanctioned.write_text(
            "printf '%s' \"$CALLER_DATABASE_URL\" |\n"
            "  python3 -B stage12_passfile.py --url-stdin --out /tmp/pgpass\n",
            encoding="utf-8",
        )
        assert_no_credential_argv_or_output(str(sanctioned))

        unsanctioned = Path(tmp) / "unsanctioned.sh"
        unsanctioned.write_text(
            "printf '%s' \"$CALLER_DATABASE_URL\" | cat\n"
            "python3 -B stage12_passfile.py --url-stdin --out /tmp/pgpass\n",
            encoding="utf-8",
        )
        try:
            assert_no_credential_argv_or_output(str(unsanctioned))
        except AssertionError:
            pass
        else:
            raise AssertionError("unsanctioned URL output was accepted")

        interposed = Path(tmp) / "interposed.sh"
        interposed.write_text(
            "printf '%s' \"$CALLER_DATABASE_URL\" |\n"
            "cat\n"
            "python3 -B stage12_passfile.py --url-stdin --out /tmp/pgpass\n",
            encoding="utf-8",
        )
        try:
            assert_no_credential_argv_or_output(str(interposed))
        except AssertionError:
            pass
        else:
            raise AssertionError("interposed URL output was accepted")


def main() -> int:
    ok("env parser", test_env_parser)
    ok("env identity", test_env_values)
    ok("approval validator", test_approval)
    ok("env file safety", test_env_file_safety)
    ok("child environment", test_child_env)
    ok("manifest parser", test_manifest)
    ok("compose semantics", test_compose)
    ok("fingerprint helpers", test_fingerprint_helpers)
    ok("job matching helpers", test_job_matching_helpers)
    ok("timeout handling", test_timeout_handling)
    ok("docker absence classifier model", test_docker_absence_classifier_model)
    ok("live database check refusals", test_live_db_checks)
    ok("migration 12 source contract", test_migration_12_source)
    ok("stage 12 operations source contract", test_stage12_operations_source)
    ok("shell logical statements", test_shell_logical_statement_joining)
    ok("shell URL backslash parity", test_shell_url_backslash_parity)
    ok("source credential argv detection", test_source_credential_argv_detection)
    ok("stage 12 control sealing/PATH/cleanup", test_stage12_control_seals_inputs_and_uses_safe_path)
    ok("stage 12 Gate 2 protected resources", test_stage12_preflight_denylist_covers_gate2_resources)
    ok("stage 12 guard failure scrubbing", test_stage12_guard_scrubs_all_failure_paths)
    ok("stage 12 migration ledger fail-closed", test_migration_ledger_fails_closed_with_fake_psql)
    ok("stage 12 preflight sealed paths", test_stage12_preflight_accepts_sealed_paths)
    ok("strict URL source contract (source only)", test_strict_url_source_contract)
    ok("EXIT cleanup status source contract", test_exit_cleanup_status_source_contract)
    ok("test runner credential source contract", test_test_runner_credential_source_contract)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
