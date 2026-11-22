#!/usr/bin/env python3
"""Non-mutating source and pure-control checks for the nms-s12gate2 probe."""
from __future__ import annotations

import hashlib
import inspect
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
sys.path.insert(0, str(TESTS_DIR))

import s12gate2_env as envmod  # noqa: E402
import s12gate2_guard as guard  # noqa: E402
import s12gate2_probe as probe  # noqa: E402
import stage12_job_matching as jobmatch  # noqa: E402
import stage12_migration12_approval as m12approval  # noqa: E402
import stage12_passfile as passfile_helper  # noqa: E402
import stage12_stale_temps as stale  # noqa: E402

PASS = 0
FAIL = 0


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


def expect_guard_error(fn, label):
    try:
        fn()
    except guard.GuardError:
        return
    raise AssertionError(f"{label} was accepted")


def expect_env_error(fn, label):
    try:
        fn()
    except envmod.S12Gate2Error:
        return
    raise AssertionError(f"{label} was accepted")


def expect_probe_error(fn, label):
    try:
        fn()
    except probe.ProbeError:
        return
    raise AssertionError(f"{label} was accepted")


def expect_approval_error(fn, label):
    try:
        fn()
    except m12approval.Stage12Migration12ApprovalError:
        return
    raise AssertionError(f"{label} was accepted")


def expect_passfile_error(fn, label):
    try:
        fn()
    except passfile_helper.PassfileError:
        return
    raise AssertionError(f"{label} was accepted")


def write_private(path, text, mode=0o600):
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)
    return path


PASSFILE_HELPER = TESTS_DIR / "stage12_passfile.py"
PASSFILE_SECRET = "stage1-secret-value-9f4c2a"


def run_passfile_cli(args, *, stdin=b"", env_extra=None, timeout=None):
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if env_extra:
        environment.update(env_extra)
    return subprocess.run(
        [sys.executable, "-B", str(PASSFILE_HELPER), *args],
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        check=False,
        timeout=timeout,
    )


def assert_passfile_secret_absent(result, secret=PASSFILE_SECRET):
    marker = secret.encode("utf-8")
    assert marker not in result.stdout, "secret appeared on stdout"
    assert marker not in result.stderr, "secret appeared on stderr"


def shell_exports_to_dict(text):
    values = {}
    for line in text.splitlines():
        parts = shlex.split(line)
        assert len(parts) == 2 and parts[0] == "export", f"unexpected export line: {line!r}"
        key, separator, value = parts[1].partition("=")
        assert separator == "=", f"unexpected export assignment: {line!r}"
        values[key] = value
    return values


def test_wrapper_integrity_and_mounts():
    wrapper = envmod.APPROVED_PSQL_WRAPPER
    info = os.lstat(wrapper)
    assert stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode)
    assert info.st_uid == os.geteuid()
    assert info.st_mode & 0o022 == 0
    assert info.st_mode & stat.S_IXUSR
    assert hashlib.sha256(wrapper.read_bytes()).hexdigest() == envmod.APPROVED_PSQL_WRAPPER_SHA256
    assert envmod.resolve_psql_cmd(str(wrapper)) == str(wrapper)
    try:
        envmod.resolve_psql_cmd("/bin/sh")
    except envmod.S12Gate2Error:
        pass
    else:
        raise AssertionError("arbitrary PSQL_CMD was accepted")
    text = wrapper.read_text(encoding="utf-8")
    assert ":/workspace" not in text
    assert "$ROOT:$ROOT" not in text
    assert "--read-only" in text
    assert "--cap-drop=ALL" in text
    assert "--network host" in text
    assert "--pull=never" in text


def test_migration_manifest():
    checksums = envmod.expected_migration_checksums()
    assert len(checksums) == 12
    assert sorted(checksums) == sorted(name.removesuffix(".sql") for name in envmod.MIGRATION_NAMES)
    for name in envmod.MIGRATION_NAMES:
        path = envmod.MIGRATIONS_DIR / name
        assert checksums[name.removesuffix(".sql")] == hashlib.sha256(path.read_bytes()).hexdigest()


def test_runtime_overrides():
    with mock.patch.dict(os.environ, {"PATH": envmod.SAFE_PATH}, clear=True):
        envmod.validate_runtime_overrides()
    with mock.patch.dict(os.environ, {"PATH": envmod.SAFE_PATH, "PYTHONPATH": "/tmp"}, clear=True):
        try:
            envmod.validate_runtime_overrides()
        except envmod.S12Gate2Error:
            pass
        else:
            raise AssertionError("PYTHONPATH override was accepted")
    with mock.patch.dict(os.environ, {"PATH": "relative/bin"}, clear=True):
        try:
            envmod.validate_runtime_overrides()
        except envmod.S12Gate2Error:
            pass
        else:
            raise AssertionError("relative PATH component was accepted")


def test_port_guard_matrix():
    with mock.patch.object(guard, "_listening_ports", return_value={55436}):
        expect_guard_error(guard._check_ports_clear, "protected port 55436")
        expect_guard_error(
            lambda: guard._check_ports_clear(allow_target_port=True, require_target_port=True),
            "protected port 55436 with target allowance",
        )
    with mock.patch.object(guard, "_listening_ports", return_value={55437}):
        guard._check_ports_clear(allow_target_port=True, require_target_port=True)
    with mock.patch.object(guard, "_listening_ports", return_value=set()):
        expect_guard_error(lambda: guard._check_ports_clear(require_target_port=True), "missing target port")
        guard._check_ports_clear()


def test_image_identity():
    container = {"Image": "sha256:abc", "Config": {"Image": envmod.IMAGE}}
    image = {"Id": "sha256:abc", "RepoDigests": ["timescale/timescaledb@sha256:def"]}
    with mock.patch.object(guard, "_inspect", return_value=image):
        guard._check_image_identity(container)
    with mock.patch.object(guard, "_inspect", return_value={"Id": "sha256:other", "RepoDigests": []}):
        expect_guard_error(lambda: guard._check_image_identity(container), "image mismatch")


def approval_text(stamp, status="approval recorded; probe execution pending"):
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


def test_approval_content_and_freshness_are_separate():
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        current = write_private(base / "current.md", approval_text(now.isoformat()))
        stamp = envmod.validate_approval_record(current)
        assert stamp is not None and stamp.tzinfo is not None
        assert envmod.validate_approval_freshness(stamp, reference=now) is not None

        # An expired approval is still valid CONTENT: expiry alone must not
        # block a teardown capture.
        expired = write_private(
            base / "expired.md",
            approval_text((now - timedelta(hours=25)).isoformat()),
        )
        expired_stamp = envmod.validate_approval_record(expired)
        assert expired_stamp is not None
        expect_env_error(
            lambda: envmod.validate_approval_freshness(expired_stamp, reference=now),
            "expired approval",
        )

        future = write_private(
            base / "future.md",
            approval_text((now + timedelta(minutes=10)).isoformat()),
        )
        future_stamp = envmod.validate_approval_record(future)
        expect_env_error(
            lambda: envmod.validate_approval_freshness(future_stamp, reference=now),
            "future approval",
        )

        offset = write_private(
            base / "offset.md",
            approval_text(now.astimezone(timezone(timedelta(hours=2))).isoformat()),
        )
        expect_env_error(
            lambda: envmod.validate_approval_record(offset),
            "non-UTC approval",
        )
        blocked = write_private(base / "blocked.md", approval_text("**REQUIRES CAPTURE**"))
        expect_env_error(
            lambda: envmod.validate_approval_record(blocked),
            "uncaptured approval",
        )

        # The content validator carries no clock parameter at all.
        signature = inspect.signature(envmod.validate_approval_record)
        assert "now" not in signature.parameters
        assert "reference" not in signature.parameters


def test_approval_timestamp_parser_is_strict_and_unique():
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        duplicate = write_private(
            base / "duplicate.md",
            approval_text(now.isoformat()) + f"- UTC approval timestamp: {now.isoformat()}\n",
        )
        expect_env_error(
            lambda: envmod.validate_approval_record(duplicate),
            "duplicate approval timestamp field",
        )
        trailing = write_private(
            base / "trailing.md",
            approval_text(now.isoformat() + " (approximate)"),
        )
        expect_env_error(
            lambda: envmod.validate_approval_record(trailing),
            "approval timestamp with trailing text",
        )
        missing = write_private(
            base / "missing.md",
            "Reference LOCAL-G2-RPROV01-001\nnms-s12gate2\nR-PROV-01\nsingle-use\n"
            "Bhaskar J Mudoi\nOwner\nNot authorized: production migration-12 retry\n",
        )
        expect_env_error(
            lambda: envmod.validate_approval_record(missing),
            "approval without a timestamp field",
        )
        clean = write_private(base / "clean.md", approval_text(now.isoformat()))
        assert envmod.validate_approval_record(clean) is not None


def test_approval_single_use_ledger():
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        # Single-use consumption ledger: atomic, fail closed, never reset.
        ledger = base / "ledger.jsonl"
        lock = base / "ledger.lock"
        assert envmod.assert_approval_unconsumed(path=ledger) is True
        event = envmod.consume_approval(
            approval_timestamp=now,
            attempt_id="attempt-1",
            path=ledger,
            lock_path=lock,
        )
        assert event["event"] == "approval_consumed"
        assert event["reference"] == envmod.APPROVAL_REF
        info = os.stat(ledger)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert "password" not in ledger.read_text(encoding="utf-8").lower()
        expect_env_error(
            lambda: envmod.assert_approval_unconsumed(path=ledger),
            "consumed approval",
        )
        expect_env_error(
            lambda: envmod.consume_approval(
                approval_timestamp=now,
                attempt_id="attempt-2",
                path=ledger,
                lock_path=lock,
            ),
            "second consumption",
        )
        # An audit event may be appended, but it never authorizes a new attempt.
        envmod.record_approval_event(
            {"event": "p4_recovery_required", "instruction": "operator recovery required"},
            attempt_id="attempt-1",
            path=ledger,
            lock_path=lock,
        )
        expect_env_error(
            lambda: envmod.assert_approval_unconsumed(path=ledger),
            "consumed approval after audit event",
        )
        # The refusal is actionable and states that tooling performs no reset.
        try:
            envmod.assert_approval_unconsumed(path=ledger)
        except envmod.S12Gate2Error as exc:
            message = str(exc)
            assert "no reset" in message
            assert envmod.APPROVAL_LEDGER_PATH.name in message
        else:
            raise AssertionError("a consumed approval was accepted")


def test_approval_ledger_fails_closed():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        malformed = base / "malformed.jsonl"
        malformed.write_text("this is not json\n", encoding="utf-8")
        os.chmod(malformed, 0o600)
        expect_env_error(
            lambda: envmod.read_approval_ledger(malformed),
            "malformed approval ledger",
        )
        broad = base / "broad.jsonl"
        broad.write_text("{}\n", encoding="utf-8")
        os.chmod(broad, 0o644)
        expect_env_error(
            lambda: envmod.read_approval_ledger(broad),
            "broad approval ledger mode",
        )
        link = base / "link.jsonl"
        target = base / "target.jsonl"
        target.write_text("", encoding="utf-8")
        os.chmod(target, 0o600)
        os.symlink(target, link)
        expect_env_error(
            lambda: envmod.read_approval_ledger(link),
            "symlinked approval ledger",
        )


def test_ledger_verification_is_pure():
    expected = {f"{index:02d}": f"checksum{index}" for index in range(1, 13)}
    rows = [(version, checksum) for version, checksum in expected.items()]
    assert probe._verify_ledger(rows, expected) == expected
    expect_probe_error(
        lambda: probe._verify_ledger(rows[:-1], expected),
        "short migration ledger",
    )
    extra = rows + [("13_extra", "checksum13")]
    expect_probe_error(
        lambda: probe._verify_ledger(extra, expected),
        "over-long migration ledger",
    )
    drifted = list(rows)
    drifted[3] = ("04_credentials", "deadbeef")
    expect_probe_error(
        lambda: probe._verify_ledger(drifted, expected),
        "migration checksum drift",
    )
    renamed = list(rows)
    renamed[0] = ("01_other", "checksum01")
    expect_probe_error(
        lambda: probe._verify_ledger(renamed, expected),
        "unexpected migration version",
    )


def test_p2_summary_reports_measured_values():
    jobs = {
        "raw": {"job_id": 11},
        "five_minute": {"job_id": 12},
        "hourly": {"job_id": 13},
    }
    chunk_counts = {
        "raw": {"before": 3, "after": 0},
        "five_minute": {"before": 4, "after": 0},
        "hourly": {"before": 5, "after": 1},
    }
    row_counts = {
        "very_old_five_minute": 0,
        "old_five_minute": 0,
        "recent_five_minute": 1,
        "very_old_hourly": 0,
        "old_hourly": 1,
        "recent_hourly": 1,
    }
    summary = probe._p2_summary(jobs, chunk_counts, row_counts)
    assert summary["raw_job_id"] == 11
    assert summary["raw_chunks_before"] == 3
    assert summary["raw_chunks_after"] == 0
    assert summary["five_minute_chunks_before"] == 4
    assert summary["hour_chunks_before"] == 5
    assert summary["hour_chunks_after"] == 1
    assert summary["very_old_five_minute_row_after"] == 0
    assert summary["recent_hourly_row_after"] == 1
    # The summary is built from the measurements, not from hardcoded labels.
    other_rows = dict(row_counts)
    other_rows["recent_hourly"] = 7
    other = probe._p2_summary(jobs, chunk_counts, other_rows)
    assert other["recent_hourly_row_after"] == 7
    assert other != summary
    expect_probe_error(
        lambda: probe._p2_summary(jobs, chunk_counts, {}),
        "incomplete P2 summary",
    )


def test_job_matching_supports_both_catalog_keys():
    view_key = ("public", "metric_if_5m_v1")
    mat_key = ("_timescaledb_internal", "_materialized_hypertable_17")
    keys = jobmatch.catalog_job_keys(*view_key, *mat_key)
    assert keys == (view_key, mat_key)
    assert jobmatch.job_matches_view(
        *view_key, *view_key, *mat_key
    )
    assert jobmatch.job_matches_view(
        *mat_key, *view_key, *mat_key
    )
    assert not jobmatch.job_matches_view(
        "_timescaledb_internal", "_materialized_hypertable_18",
        *view_key, *mat_key,
    )
    assert jobmatch.catalog_job_keys(*view_key, *view_key) == (view_key,)


def test_retention_components_are_checked_exactly():
    five = {
        "year": 0, "month": 0, "day": 90,
        "hour": 0, "minute": 0, "second": 0,
    }
    hourly = {
        "YEAR": 1, "MONTH": 0, "DAY": 0,
        "HOUR": 0, "MINUTE": 0, "SECOND": 0,
    }
    assert jobmatch.retention_components_match("metric_if_5m_v1", five)
    assert jobmatch.retention_components_match("metric_if_1h_v1", hourly)
    assert not jobmatch.retention_components_match(
        "metric_if_5m_v1", {**five, "day": 89}
    )
    assert not jobmatch.retention_components_match(
        "metric_if_5m_v1", {**five, "day": 90.5}
    )
    assert not jobmatch.retention_components_match(
        "metric_if_1h_v1", {**hourly, "year": 0, "day": 365}
    )
    assert not jobmatch.retention_components_match(
        "metric_if_1h_v1", {"year": 1}
    )
    component_sql = jobmatch.retention_component_sql("drop_after")
    for name in jobmatch.RETENTION_COMPONENT_NAMES:
        assert f"EXTRACT({name.upper()} FROM drop_after)" in component_sql


def test_migration12_approval_artifact():
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        def artifact(**overrides):
            values = {
                "database": "nms_stage12_test",
                "scope": "migration-12",
                "approved_at": now.isoformat(),
                "approved_by": "Owner",
            }
            values.update(overrides)
            return "\n".join(f"{key}={value}" for key, value in values.items()) + "\n"

        good = write_private(base / "good.approval", artifact())
        parsed = m12approval.validate_approval_file(good, now=now)
        assert parsed["database"] == "nms_stage12_test"
        assert parsed["scope"] == "migration-12"
        assert m12approval.validate_approval_file(good, now=now) == parsed

        wrong_db = write_private(base / "db.approval", artifact(database="nms_s12gate2"))
        expect_approval_error(
            lambda: m12approval.validate_approval_file(wrong_db, now=now),
            "wrong migration-12 target",
        )
        wrong_scope = write_private(base / "scope.approval", artifact(scope="production"))
        expect_approval_error(
            lambda: m12approval.validate_approval_file(wrong_scope, now=now),
            "wrong migration-12 scope",
        )
        expired = write_private(
            base / "expired.approval",
            artifact(approved_at=(now - timedelta(hours=25)).isoformat()),
        )
        expect_approval_error(
            lambda: m12approval.validate_approval_file(expired, now=now),
            "expired migration-12 approval",
        )
        future = write_private(
            base / "future.approval",
            artifact(approved_at=(now + timedelta(minutes=10)).isoformat()),
        )
        expect_approval_error(
            lambda: m12approval.validate_approval_file(future, now=now),
            "future migration-12 approval",
        )
        missing = write_private(
            base / "missing.approval",
            "database=nms_stage12_test\nscope=migration-12\n",
        )
        expect_approval_error(
            lambda: m12approval.validate_approval_file(missing, now=now),
            "incomplete migration-12 approval",
        )
        broad = write_private(base / "broad.approval", artifact(), mode=0o644)
        expect_approval_error(
            lambda: m12approval.validate_approval_file(broad, now=now),
            "broad migration-12 approval mode",
        )
        link = base / "link.approval"
        os.symlink(good, link)
        expect_approval_error(
            lambda: m12approval.validate_approval_file(link, now=now),
            "symlinked migration-12 approval",
        )


def test_passfile_helper_keeps_credentials_out_of_arguments():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        url = "postgresql://nms_stage12_test:secret-value@127.0.0.1:55436/nms_stage12_test"
        target = base / "pgpass"
        environment = passfile_helper.write_passfile(target, url)
        info = os.stat(target)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert environment["PGHOST"] == "127.0.0.1"
        assert environment["PGPORT"] == "55436"
        assert environment["PGUSER"] == "nms_stage12_test"
        assert environment["PGDATABASE"] == "nms_stage12_test"
        assert environment["PGPASSFILE"] == str(target)
        assert "secret-value" not in "".join(f"{key}={value}" for key, value in environment.items())
        assert target.read_text(encoding="utf-8") == (
            "127.0.0.1:55436:nms_stage12_test:nms_stage12_test:secret-value\n"
        )
        expect_env_error = False
        try:
            passfile_helper.write_passfile(base / "other", "postgresql://u:p@db.example.test:5432/d")
        except passfile_helper.PassfileError:
            expect_env_error = True
        assert expect_env_error, "non-loopback host was accepted"
        try:
            passfile_helper.write_passfile(base / "nopass", "postgresql://u@127.0.0.1:5432/d")
        except passfile_helper.PassfileError:
            pass
        else:
            raise AssertionError("URL without a password was accepted")
        try:
            passfile_helper.write_passfile(
                base / "query", "postgresql://u:p@127.0.0.1:5432/d?options=-c%20x"
            )
        except passfile_helper.PassfileError:
            pass
        else:
            raise AssertionError("unsupported URL query parameter was accepted")


def test_passfile_helper_handles_restrictive_umask():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "umask-pgpass"
        previous = os.umask(0o777)
        try:
            environment = passfile_helper.write_passfile(target, url)
        finally:
            os.umask(previous)
        info = os.stat(target)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert info.st_uid == os.geteuid()
        assert environment["PGPASSFILE"] == str(target)
        assert target.read_text(encoding="utf-8") == (
            "127.0.0.1:55436:db:u:" + PASSFILE_SECRET + "\n"
        )


def test_passfile_helper_preserves_unsafe_existing_target():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = write_private(base / "unsafe-pgpass", "unchanged\n", mode=0o644)
        before = os.stat(target)
        expect_passfile_error(
            lambda: passfile_helper.write_passfile(target, url),
            "broad-mode existing target",
        )
        after = os.stat(target)
        assert target.read_text(encoding="utf-8") == "unchanged\n"
        assert stat.S_IMODE(after.st_mode) == 0o644
        assert after.st_ino == before.st_ino


def test_passfile_helper_refuses_hardlink_target():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        original = write_private(base / "original", "unchanged\n")
        target = base / "hardlink-pgpass"
        os.link(original, target)
        before = os.stat(original)
        expect_passfile_error(
            lambda: passfile_helper.write_passfile(target, url),
            "hardlinked destination",
        )
        after = os.stat(original)
        assert original.read_text(encoding="utf-8") == "unchanged\n"
        assert target.read_text(encoding="utf-8") == "unchanged\n"
        assert after.st_ino == before.st_ino
        assert after.st_nlink == 2


def test_passfile_helper_supports_mktemp_target():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        fd, name = tempfile.mkstemp(prefix=".stage12-pgpass-", dir=base)
        os.close(fd)
        target = Path(name)
        os.chmod(target, 0o600)
        before = os.stat(target)
        assert before.st_size == 0
        assert before.st_nlink == 1
        environment = passfile_helper.write_passfile(target, url)
        after = os.stat(target)
        assert environment["PGPASSFILE"] == str(target)
        assert stat.S_IMODE(after.st_mode) == 0o600
        assert after.st_uid == os.geteuid()
        assert target.read_text(encoding="utf-8") == (
            "127.0.0.1:55436:db:u:" + PASSFILE_SECRET + "\n"
        )


def test_passfile_helper_cleans_up_new_target_on_initialization_failure():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "cleanup-pgpass"
        with mock.patch.object(
            passfile_helper.os,
            "fchmod",
            side_effect=OSError(5, "injected"),
        ):
            expect_passfile_error(
                lambda: passfile_helper.write_passfile(target, url),
                "injected fchmod failure",
            )
        assert not target.exists()


def test_passfile_helper_refuses_identity_mismatch():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = write_private(base / "target-pgpass", "unchanged\n")
        decoy = write_private(base / "decoy-pgpass", "decoy\n")
        decoy_info = os.lstat(decoy)
        with mock.patch.object(
            passfile_helper.os,
            "lstat",
            return_value=decoy_info,
        ):
            expect_passfile_error(
                lambda: passfile_helper.write_passfile(target, url),
                "replaced existing target",
            )
        assert target.read_text(encoding="utf-8") == "unchanged\n"
        assert decoy.read_text(encoding="utf-8") == "decoy\n"
        assert stat.S_IMODE(os.stat(target).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(decoy).st_mode) == 0o600


def test_passfile_helper_cli_stdin_success():
    url = (
        "postgresql://u%27ser:"
        f"{PASSFILE_SECRET}@127.0.0.1:55436/db%20name?sslmode=disable"
    )
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        shell_out = base / "shell-pgpass"
        conninfo_out = base / "conninfo-pgpass"
        args = ["--url-stdin", "--out", str(shell_out), "--shell"]
        result = run_passfile_cli(args, stdin=url.encode("utf-8"))
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        assert all(PASSFILE_SECRET not in arg for arg in args)
        assert_passfile_secret_absent(result)
        values = shell_exports_to_dict(result.stdout.decode("utf-8"))
        assert values["PGHOST"] == "127.0.0.1"
        assert values["PGPORT"] == "55436"
        assert values["PGDATABASE"] == "db name"
        assert values["PGUSER"] == "u'ser"
        assert values["PGPASSFILE"] == str(shell_out)
        assert values["PGSSLMODE"] == "disable"
        info = os.stat(shell_out)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert info.st_uid == os.geteuid()
        assert shell_out.read_text(encoding="utf-8") == (
            "127.0.0.1:55436:db name:u'ser:" + PASSFILE_SECRET + "\n"
        )

        args = ["--url-stdin", "--out", str(conninfo_out), "--conninfo"]
        result = run_passfile_cli(args, stdin=url.encode("utf-8"))
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        assert all(PASSFILE_SECRET not in arg for arg in args)
        assert_passfile_secret_absent(result)
        conninfo_text = result.stdout.decode("utf-8").strip()
        assert "\n" not in conninfo_text
        assert "password=" not in conninfo_text
        assert "PGPASSWORD" not in conninfo_text
        assert "host='127.0.0.1'" in conninfo_text
        assert "port='55436'" in conninfo_text
        assert "dbname='db name'" in conninfo_text
        assert "user='u\\'ser'" in conninfo_text
        assert f"passfile='{conninfo_out}'" in conninfo_text
        assert "sslmode='disable'" in conninfo_text
        info = os.stat(conninfo_out)
        assert stat.S_IMODE(info.st_mode) == 0o600


def test_passfile_helper_cli_stdin_boundaries():
    prefix = "postgresql://nms_stage12_test:secret-value@127.0.0.1:55436/"
    database = "d" * (passfile_helper.MAX_URL_BYTES - len(prefix))
    url = prefix + database
    assert len(url.encode("utf-8")) == passfile_helper.MAX_URL_BYTES
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        out = base / "exact-pgpass"
        result = run_passfile_cli(
            ["--url-stdin", "--out", str(out), "--conninfo"],
            stdin=url.encode("utf-8"),
        )
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        assert_passfile_secret_absent(result, "secret-value")
        assert stat.S_IMODE(os.stat(out).st_mode) == 0o600

        oversized_out = base / "oversized-pgpass"
        result = run_passfile_cli(
            ["--url-stdin", "--out", str(oversized_out), "--conninfo"],
            stdin=(url + "d").encode("utf-8"),
        )
        assert result.returncode == 2
        assert b"DATABASE_URL is too long" in result.stderr
        assert_passfile_secret_absent(result, "secret-value")
        assert not oversized_out.exists()


def test_passfile_helper_cli_stdin_rejections():
    url = f"postgresql://nms_stage12_test:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    cases = (
        ("empty", b""),
        ("nul", url.encode("utf-8") + b"\x00"),
        ("carriage-return", url.encode("utf-8") + b"\r"),
        ("newline", url.encode("utf-8") + b"\n"),
        ("encoded-newline", f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db%0A".encode("utf-8")),
        ("malformed", b"not-a-url"),
        ("invalid-utf8", f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db".encode("utf-8") + b"\xff"),
        ("unsupported-query", f"{url}?options=-c%20x".encode("utf-8")),
    )
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for label, payload in cases:
            out = base / f"{label}-pgpass"
            result = run_passfile_cli(
                ["--url-stdin", "--out", str(out), "--conninfo"],
                stdin=payload,
            )
            assert result.returncode == 2, f"{label}: {result.stderr!r}"
            assert result.stdout == b"", label
            assert result.stderr.startswith(b"stage12-passfile: refused: "), label
            assert b"postgresql://" not in result.stderr, label
            assert_passfile_secret_absent(result)
            assert not out.exists(), label


def test_passfile_helper_cli_path_and_flag_failures():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)

        conflict_out = base / "conflict-pgpass"
        args = ["--url-stdin", "--out", str(conflict_out), "--shell", "--conninfo"]
        result = run_passfile_cli(args, stdin=url.encode("utf-8"))
        assert result.returncode == 2
        assert result.stdout == b""
        assert all(PASSFILE_SECRET not in arg for arg in args)
        assert_passfile_secret_absent(result)
        assert b"not allowed with argument" in result.stderr
        assert not conflict_out.exists()

        blocker = base / "blocker"
        blocker.write_text("not a directory", encoding="utf-8")
        blocked_out = blocker / "pgpass"
        result = run_passfile_cli(
            ["--url-stdin", "--out", str(blocked_out), "--conninfo"],
            stdin=url.encode("utf-8"),
        )
        assert result.returncode == 2
        assert b"cannot create passfile" in result.stderr
        assert_passfile_secret_absent(result)
        assert not blocked_out.exists()

        directory_out = base / "directory-out"
        directory_out.mkdir()
        result = run_passfile_cli(
            ["--url-stdin", "--out", str(directory_out), "--conninfo"],
            stdin=url.encode("utf-8"),
        )
        assert result.returncode == 2
        assert b"cannot create passfile" in result.stderr
        assert_passfile_secret_absent(result)

        target = base / "symlink-target"
        write_private(target, "unchanged\n")
        link = base / "symlink-pgpass"
        os.symlink(target, link)
        result = run_passfile_cli(
            ["--url-stdin", "--out", str(link), "--conninfo"],
            stdin=url.encode("utf-8"),
        )
        assert result.returncode == 2
        assert b"cannot create passfile" in result.stderr
        assert_passfile_secret_absent(result)
        assert link.is_symlink()
        assert target.read_text(encoding="utf-8") == "unchanged\n"


def test_passfile_helper_cli_rejects_control_characters_in_out_path():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for character, label in (("\n", "newline"), ("\r", "carriage-return")):
            for output_flag in ("--shell", "--conninfo"):
                existing = write_private(
                    base / f"existing-{label}{character}-{output_flag[2:]}-pgpass",
                    "unchanged\n",
                )
                before = os.stat(existing)
                result = run_passfile_cli(
                    ["--url-stdin", "--out", str(existing), output_flag],
                    stdin=url.encode("utf-8"),
                )
                after = os.stat(existing)
                assert result.returncode == 2, f"{label} {output_flag}: {result.stderr!r}"
                assert result.stdout == b"", (label, output_flag)
                assert b"passfile path contains a control character" in result.stderr
                assert_passfile_secret_absent(result)
                assert existing.read_text(encoding="utf-8") == "unchanged\n"
                assert stat.S_IMODE(after.st_mode) == stat.S_IMODE(before.st_mode)

                absent = base / f"absent-{label}{character}-{output_flag[2:]}-pgpass"
                result = run_passfile_cli(
                    ["--url-stdin", "--out", str(absent), output_flag],
                    stdin=url.encode("utf-8"),
                )
                assert result.returncode == 2, f"{label} {output_flag}: {result.stderr!r}"
                assert result.stdout == b"", (label, output_flag)
                assert b"passfile path contains a control character" in result.stderr
                assert_passfile_secret_absent(result)
                assert not absent.exists()


def test_passfile_helper_cli_fifo_destination_does_not_block():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        if not _fifo_capability(base):
            print("SKIP: FIFO passfile destination (capability check failed)")
            return
        fifo = base / "fifo-pgpass"
        os.mkfifo(fifo)
        before = os.lstat(fifo)
        neighbor = write_private(base / "neighbor", "unchanged\n")
        try:
            result = run_passfile_cli(
                ["--url-stdin", "--out", str(fifo), "--conninfo"],
                stdin=url.encode("utf-8"),
                timeout=5,
            )
        except subprocess.TimeoutExpired:
            raise AssertionError("helper blocked on FIFO destination") from None
        after = os.lstat(fifo)
        assert result.returncode == 2, result.stderr.decode("utf-8", "replace")
        assert result.stdout == b""
        assert result.stderr.startswith(b"stage12-passfile: refused: ")
        assert b"not a regular file" in result.stderr
        assert_passfile_secret_absent(result)
        assert neighbor.read_text(encoding="utf-8") == "unchanged\n"
        assert stat.S_ISFIFO(after.st_mode)
        assert after.st_ino == before.st_ino


def test_passfile_helper_cli_environment_mode_compatibility():
    url = f"postgresql://u:{PASSFILE_SECRET}@127.0.0.1:55436/db"
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        out = base / "env-pgpass"
        args = ["--out", str(out), "--shell"]
        result = run_passfile_cli(args, env_extra={"DATABASE_URL": url})
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        assert all(PASSFILE_SECRET not in arg for arg in args)
        assert_passfile_secret_absent(result)
        values = shell_exports_to_dict(result.stdout.decode("utf-8"))
        assert values["PGUSER"] == "u"
        assert values["PGPASSFILE"] == str(out)
        assert stat.S_IMODE(os.stat(out).st_mode) == 0o600


def test_evidence_directory_rules():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        evidence = base / "evidence"
        evidence.mkdir(mode=0o700)
        os.chmod(evidence, 0o700)
        assert probe._prepare_evidence_dir(evidence) == evidence
        write_private(evidence / "s12gate2-evidence.json", "{}", mode=0o600)
        expect_probe_error(
            lambda: probe._prepare_evidence_dir(evidence, allow_existing=False),
            "non-empty evidence directory",
        )
        assert probe._prepare_evidence_dir(evidence, allow_existing=True) == evidence
        write_private(evidence / "unexpected.txt", "x", mode=0o600)
        expect_probe_error(
            lambda: probe._prepare_evidence_dir(evidence, allow_existing=True),
            "unexpected evidence file",
        )
        (evidence / "unexpected.txt").unlink()
        os.symlink(base / "elsewhere", evidence / "link")
        expect_probe_error(
            lambda: probe._prepare_evidence_dir(evidence, allow_existing=True),
            "symlink inside the evidence directory",
        )
        broad = base / "broad"
        broad.mkdir()
        os.chmod(broad, 0o755)
        expect_probe_error(
            lambda: probe._prepare_evidence_dir(broad),
            "broad evidence directory mode",
        )


def test_signal_safe_cleanup_contract():
    previous_term = signal.getsignal(signal.SIGTERM)
    previous_int = signal.getsignal(signal.SIGINT)
    try:
        installed = probe._install_p4_signal_handlers()
        assert set(installed) == {signal.SIGTERM, signal.SIGINT}
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        try:
            handler(signal.SIGTERM, None)
        except probe.P4Interrupted:
            pass
        else:
            raise AssertionError("SIGTERM handler did not raise P4Interrupted")
        probe._restore_signal_handlers(installed)
        assert signal.getsignal(signal.SIGTERM) is previous_term
        assert signal.getsignal(signal.SIGINT) is previous_int
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_int)


def test_stale_temp_cleanup_is_scoped():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        stale = base / ".s12gate2-pgpass-stale"
        stale.write_text("x", encoding="utf-8")
        os.chmod(stale, 0o600)
        with mock.patch.object(envmod, "ROOT", base):
            probe._cleanup_stale_repo_temps()
        assert not stale.exists()
        broad = base / ".s12gate2-pgpass-broad"
        broad.write_text("x", encoding="utf-8")
        os.chmod(broad, 0o644)
        with mock.patch.object(envmod, "ROOT", base):
            expect_probe_error(
                probe._cleanup_stale_repo_temps,
                "broad stale temp file",
            )


def expect_stale_error(fn, label):
    try:
        fn()
    except stale.StaleTempError:
        return
    raise AssertionError(f"{label} was accepted")


def test_stale_temp_sweep_refuses_unsafe_entries():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        safe = base / ".stage12-pgpass-abcdef"
        safe.write_text("not-a-real-secret", encoding="utf-8")
        os.chmod(safe, 0o600)
        removed = stale.sweep(base, [".stage12-pgpass-*"])
        assert removed == [".stage12-pgpass-abcdef"]
        assert not safe.exists()

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        broad = base / ".stage12-pgpass-broad"
        broad.write_text("x", encoding="utf-8")
        os.chmod(broad, 0o644)
        expect_stale_error(
            lambda: stale.sweep(base, [".stage12-pgpass-*"]),
            "broad-mode stale passfile",
        )
        assert broad.exists(), "an unsafe stale entry was deleted"

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "target"
        target.write_text("x", encoding="utf-8")
        os.chmod(target, 0o600)
        link = base / ".stage12-pgpass-link"
        os.symlink(target, link)
        expect_stale_error(
            lambda: stale.sweep(base, [".stage12-pgpass-*"]),
            "symlinked stale passfile",
        )
        assert link.is_symlink(), "a symlinked stale entry was removed"
        assert target.exists(), "a symlink target was touched"

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        directory = base / ".stage12-pgpass-dir"
        directory.mkdir()
        expect_stale_error(
            lambda: stale.sweep(base, [".stage12-pgpass-*"]),
            "stale temp directory",
        )
        assert directory.is_dir(), "a stale directory was removed"


def test_migrate_sweep_covers_every_created_pattern():
    text = (ROOT / "db/scripts/migrate.sh").read_text(encoding="utf-8")
    created = set(re.findall(r'mktemp "\$ROOT/([^"]+)"', text))
    assert created, "no temporary-file patterns were found in the runner"
    swept = set(re.findall(r"--pattern '([^']+)'", text))
    missing = {template.replace("XXXXXX", "*") for template in created} - swept
    assert not missing, f"temporary patterns are created but never swept: {sorted(missing)}"
    # The sweep must run before the live passfile is created, otherwise it
    # would delete the secret of the running invocation.
    sweep_at = text.index("stage12_stale_temps.py")
    for template in created:
        assert text.index(f'mktemp "$ROOT/{template}"') > sweep_at
    # The sweep must also run before the preflight, so residue is reclaimed
    # even when the preflight refuses.
    preflight_at = text.index('"$ROOT/db/scripts/stage12-preflight.sh"')
    assert sweep_at < preflight_at, "the sweep does not precede the preflight"
    # The migration-12 authorization gate must still precede every filesystem
    # side effect, including the sweep.
    gate_at = text.index("stage12_migration12_approval.py")
    assert gate_at < sweep_at, "the approval gate does not precede the sweep"
    assert "stage12_stale_temps.py" in text
    assert "cleanup_stale_temps" not in text


def test_freshness_is_enforced_only_for_starting_work():
    guard_text = (ROOT / "db/tests/s12gate2_guard.py").read_text(encoding="utf-8")
    probe_text = (ROOT / "db/tests/s12gate2_probe.py").read_text(encoding="utf-8")
    initial = guard_text.split("def initial(")[1].split("def existing(")[0]
    existing = guard_text.split("def existing(")[1].split("def teardown(")[0]
    run_probe = probe_text.split("def run_probe(")[1].split("def _catalog(")[0]
    capture = probe_text.split("def capture(")[1].split("def main(")[0]
    # Freshness gates starting work only.
    assert "validate_approval_freshness" in initial
    assert "validate_approval_freshness" not in existing
    assert "validate_approval_freshness" in run_probe
    assert "validate_approval_freshness" not in capture
    # Freshness is checked before the approval is consumed.
    assert run_probe.index("validate_approval_freshness") < run_probe.index("consume_approval")
    # Capture and teardown keep every safety gate.
    for required in ("guard.existing", "_verify_ledger", "validate_approval_record"):
        assert required in capture, f"capture lost the {required} gate"
    for required in ("_check_target_existing", "_check_ports_clear", "_check_protected_not_target"):
        assert required in existing, f"the guard lost the {required} check"
    assert "validate_approval_record" in existing


def test_ledger_read_is_descriptor_based_and_durable():
    text = (ROOT / "db/tests/s12gate2_env.py").read_text(encoding="utf-8")
    read_block = text.split("def _read_ledger_text(")[1].split("\ndef ")[0]
    assert "os.open" in read_block
    assert "O_NOFOLLOW" in read_block
    assert "os.fstat" in read_block
    assert "read_text" not in read_block
    write_block = text.split("def _write_ledger_event(")[1].split("\ndef ")[0]
    assert "os.fsync" in write_block
    assert "_fsync_parent_directory" in write_block
    sync_block = text.split("def _fsync_parent_directory(")[1].split("\ndef ")[0]
    assert "os.fsync" in sync_block
    assert "S12Gate2Error" in sync_block


def test_documentation_matches_the_enforced_approval_behaviour():
    evidence = (ROOT / "docs/STAGE_12_VERIFICATION_EVIDENCE.md").read_text(encoding="utf-8")
    implementation = (ROOT / "docs/STAGE_12_G2_PROBE_IMPLEMENTATION.md").read_text(encoding="utf-8")
    no_reset_phrases = (
        "no reset",
        "never reset",
        "performs no reset",
        "no tool resets",
        "never automatically",
    )
    for name, text in (("evidence", evidence), ("implementation", implementation)):
        assert "new owner approval reference" not in text, f"{name} still promises a new reference"
        lowered = text.lower()
        assert any(phrase in lowered for phrase in no_reset_phrases), (
            f"{name} does not state that tooling performs no reset"
        )
    # The fixed reference is documented, not rotated.
    assert envmod.APPROVAL_REF in evidence
    assert envmod.APPROVAL_REF in implementation
    # The conditional app_crypto check is disclosed.
    assert "when the schema and table exist" in implementation
    # L-E: the sanctioned teardown obtains approval-content validation
    # through its mandatory capture step, and the guard's teardown phase
    # enforces the resource and target-identity protections independently.
    lowered_impl = implementation.lower()
    assert "capture step" in lowered_impl or "through its capture" in lowered_impl
    assert "s12gate2_guard.py teardown" in implementation
    # L-F: the clock-parameter removal is scoped to the Gate 2 validator.
    addendum = (ROOT / "docs/STAGE_12_RESIDUAL_RISK_ADDENDUM.md").read_text(encoding="utf-8")
    assert "Gate 2 approval content validator" in addendum
    assert "runner-failure" in addendum


def test_passfile_helper_rejects_malformed_urls():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for url in (
            "postgresql://u:p@127.0.0.1:notaport/d",
            "postgresql://u:p@[::1/d",
            "postgresql://u:p@127.0.0.1:99999/d",
        ):
            try:
                passfile_helper.write_passfile(base / "pgpass", url)
            except passfile_helper.PassfileError:
                continue
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(
                    f"malformed URL raised {type(exc).__name__} instead of PassfileError"
                ) from exc
            raise AssertionError(f"malformed URL was accepted")


def test_ledger_durability_failure_fails_closed():
    """A failed parent-directory fsync must abort the consumption.

    Isolation: every ledger and lock path is an explicit temporary path, and
    the test records the paths the code actually used, so the repository
    approval ledger and lock are never touched. The test never requires the
    real ledger to be absent.
    """
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        ledger = base / "ledger.jsonl"
        lock = base / "ledger.lock"
        observed = []
        real_read = envmod.read_approval_ledger
        real_lock = envmod._open_ledger_lock

        def recording_read(path=None):
            observed.append(("read", path))
            return real_read(path)

        def recording_lock(path):
            observed.append(("lock", path))
            return real_lock(path)

        now = datetime.now(timezone.utc)
        with mock.patch.object(envmod, "read_approval_ledger", recording_read), mock.patch.object(
            envmod, "_open_ledger_lock", recording_lock
        ):
            # The first fsync (file) succeeds; the second (parent directory)
            # fails, so the durability path is what breaks.
            with mock.patch.object(
                envmod.os, "fsync", side_effect=[None, OSError(5, "injected")]
            ):
                try:
                    envmod.consume_approval(
                        approval_timestamp=now,
                        attempt_id="attempt-durability",
                        path=ledger,
                        lock_path=lock,
                    )
                except envmod.S12Gate2Error as exc:
                    assert "durably record" in str(exc), str(exc)
                else:
                    raise AssertionError("a failed durability sync was reported as recorded")

        # Isolation: only temporary paths were used.
        assert observed, "no ledger access was observed"
        for kind, path in observed:
            assert path is not None, f"{kind} was called without an explicit path"
            assert Path(path) != envmod.APPROVAL_LEDGER_PATH
            assert Path(path) != envmod.APPROVAL_LEDGER_LOCK_PATH
            assert Path(path).parent == base, f"{kind} used a path outside the temporary directory: {path}"
        # The entry may already be on disk, so the approval must be treated as
        # consumed: a later attempt is refused.
        expect_env_error(
            lambda: envmod.consume_approval(
                approval_timestamp=now,
                attempt_id="attempt-durability-2",
                path=ledger,
                lock_path=lock,
            ),
            "approval after a failed durability sync",
        )


def _lock_state(path):
    info = os.lstat(path)
    state = {
        "mode": stat.S_IMODE(info.st_mode),
        "uid": info.st_uid,
        "size": info.st_size,
        "is_symlink": stat.S_ISLNK(info.st_mode),
        "is_dir": stat.S_ISDIR(info.st_mode),
    }
    if state["is_symlink"]:
        state["target"] = os.readlink(path)
    return state


def test_ledger_lock_file_refusals():
    # A directory at the lock path is refused and left untouched.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.mkdir()
        before = _lock_state(lock)
        expect_env_error(lambda: envmod._open_ledger_lock(lock), "directory lock file")
        assert _lock_state(lock) == before

    # A group/world-accessible lock file is refused and left untouched.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.write_text("", encoding="utf-8")
        os.chmod(lock, 0o666)
        before = _lock_state(lock)
        expect_env_error(lambda: envmod._open_ledger_lock(lock), "broad-mode lock file")
        assert _lock_state(lock) == before

    # A foreign owner is simulated with a narrowly scoped geteuid mock; no
    # privileged operation and no ownership change is performed.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.write_text("", encoding="utf-8")
        os.chmod(lock, 0o600)
        before = _lock_state(lock)
        real_uid = os.geteuid()
        with mock.patch.object(envmod.os, "geteuid", return_value=real_uid + 1):
            expect_env_error(
                lambda: envmod._open_ledger_lock(lock), "foreign-owner lock file"
            )
        assert os.geteuid() == real_uid, "the geteuid mock outlived the refusal"
        assert _lock_state(lock) == before

    # A symlinked lock file is refused; neither the link nor its target moves.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "target"
        target.write_text("", encoding="utf-8")
        os.chmod(target, 0o600)
        lock = base / "ledger.lock"
        os.symlink(target, lock)
        before = _lock_state(lock)
        target_before = _lock_state(target)
        expect_env_error(lambda: envmod._open_ledger_lock(lock), "symlinked lock file")
        assert _lock_state(lock) == before
        assert _lock_state(target) == target_before


def _fifo_capability(base):
    """Establish whether a FIFO can be created and opened the way the helper opens it.

    Returns True only when the platform performs the operation. This is a
    capability probe, not a skip: once it succeeds, an unexpected failure
    inside the helper must fail the test.
    """
    path = base / "capability.fifo"
    try:
        os.mkfifo(path)
    except (AttributeError, OSError):
        return False
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        return False
    os.close(fd)
    return True


def test_ledger_lock_descriptor_is_closed_once():
    """Every descriptor the lock helper acquires is closed exactly once.

    Only temporary directories and explicit temporary lock paths are used. The
    real approval ledger and lock are never referenced, and their absence is
    never asserted. The recording wrappers delegate to the real open/close so
    the underlying behaviour is preserved, and they are restored before the
    temporary directory is removed.
    """
    real_open, real_close = os.open, os.close

    def wrappers():
        opened, closed = [], []

        def recording_open(path, flags, mode=0o777):
            fd = real_open(path, flags, mode)
            opened.append(fd)
            return fd

        def recording_close(fd):
            closed.append(fd)
            return real_close(fd)

        return opened, closed, recording_open, recording_close

    # A descriptor is acquired and then refused as a non-regular file.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        if not _fifo_capability(base):
            print("SKIP: FIFO lock scenario (capability check failed)")
        else:
            fifo = base / "ledger.lock"
            os.mkfifo(fifo)
            opened, closed, recording_open, recording_close = wrappers()
            with mock.patch.object(envmod.os, "open", recording_open), mock.patch.object(
                envmod.os, "close", recording_close
            ):
                expect_env_error(
                    lambda: envmod._open_ledger_lock(fifo), "FIFO lock file"
                )
            assert os.open is real_open and os.close is real_close
            assert len(opened) == 1, "the refusal did not acquire a descriptor"
            assert closed == opened, "the acquired descriptor was not closed exactly once"

    # A descriptor is acquired and then refused for a foreign owner.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.write_text("", encoding="utf-8")
        os.chmod(lock, 0o600)
        before = _lock_state(lock)
        opened, closed, recording_open, recording_close = wrappers()
        real_uid = os.geteuid()
        with mock.patch.object(envmod.os, "geteuid", return_value=real_uid + 1):
            with mock.patch.object(envmod.os, "open", recording_open), mock.patch.object(
                envmod.os, "close", recording_close
            ):
                expect_env_error(
                    lambda: envmod._open_ledger_lock(lock), "foreign-owner lock file"
                )
        assert os.open is real_open and os.close is real_close
        assert os.geteuid() == real_uid, "the geteuid mock outlived the refusal"
        assert len(opened) == 1, "the refusal did not acquire a descriptor"
        assert closed == opened, "the acquired descriptor was not closed exactly once"
        assert _lock_state(lock) == before

    # A descriptor is acquired and then refused for a broad mode.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.write_text("", encoding="utf-8")
        os.chmod(lock, 0o666)
        before = _lock_state(lock)
        opened, closed, recording_open, recording_close = wrappers()
        with mock.patch.object(envmod.os, "open", recording_open), mock.patch.object(
            envmod.os, "close", recording_close
        ):
            expect_env_error(
                lambda: envmod._open_ledger_lock(lock), "broad-mode lock file"
            )
        assert os.open is real_open and os.close is real_close
        assert len(opened) == 1, "the refusal did not acquire a descriptor"
        assert closed == opened, "the acquired descriptor was not closed exactly once"
        assert _lock_state(lock) == before

    # The open itself fails for a directory, so no descriptor is acquired.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.mkdir()
        before = _lock_state(lock)
        opened, closed, recording_open, recording_close = wrappers()
        with mock.patch.object(envmod.os, "open", recording_open), mock.patch.object(
            envmod.os, "close", recording_close
        ):
            expect_env_error(
                lambda: envmod._open_ledger_lock(lock), "directory lock file"
            )
        assert os.open is real_open and os.close is real_close
        assert opened == [], "a descriptor was acquired for a directory"
        assert closed == [], "a descriptor was closed although none was acquired"
        assert _lock_state(lock) == before

    # The open itself fails for a symlink, so no descriptor is acquired.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        target = base / "target"
        target.write_text("", encoding="utf-8")
        os.chmod(target, 0o600)
        lock = base / "ledger.lock"
        os.symlink(target, lock)
        before = _lock_state(lock)
        target_before = _lock_state(target)
        opened, closed, recording_open, recording_close = wrappers()
        with mock.patch.object(envmod.os, "open", recording_open), mock.patch.object(
            envmod.os, "close", recording_close
        ):
            expect_env_error(
                lambda: envmod._open_ledger_lock(lock), "symlinked lock file"
            )
        assert os.open is real_open and os.close is real_close
        assert opened == [], "a descriptor was acquired for a symlink"
        assert closed == [], "a descriptor was closed although none was acquired"
        assert _lock_state(lock) == before
        assert _lock_state(target) == target_before

    # The success path leaves the returned descriptor open; the caller closes it.
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        lock = base / "ledger.lock"
        lock.write_text("", encoding="utf-8")
        os.chmod(lock, 0o600)
        opened, closed, recording_open, recording_close = wrappers()
        with mock.patch.object(envmod.os, "open", recording_open), mock.patch.object(
            envmod.os, "close", recording_close
        ):
            fd = envmod._open_ledger_lock(lock)
            assert closed == [], "the helper closed the descriptor it returned"
            assert opened == [fd]
            os.fstat(fd)  # the returned descriptor is still open
            # The caller's own close, observed by the recording wrapper.
            recording_close(fd)
            assert closed == [fd], "the caller's close was not observed exactly once"
        assert os.open is real_open and os.close is real_close


def test_static_check_declares_the_stale_temp_helper():
    """The stale-temp helper must stay in the declared AST/syntax list.

    The assertion targets the declared list that feeds ``ast.parse`` in the
    static check, not the existence or importability of the module.
    """
    text = (ROOT / "db/scripts/s12gate2-static-check.sh").read_text(encoding="utf-8")
    match = re.search(
        r"for name in \(([^)]*)\):\s*\n"
        r"\s*path = Path\(\"db/tests\"\) / name\s*\n"
        r"\s*try:\s*\n"
        r"\s*ast\.parse\(",
        text,
    )
    assert match is not None, "the explicit AST module list was not found"
    declared = {
        item.strip().strip('"')
        for item in match.group(1).split(",")
        if item.strip()
    }
    assert "stage12_stale_temps.py" in declared, (
        f"the stale-temp helper is not in the declared AST list: {sorted(declared)}"
    )
    assert "stage12_passfile.py" in declared
    assert "stage12_migration12_approval.py" in declared


def test_source_contracts():
    runner = (ROOT / "db/scripts/s12gate2-migrate.sh").read_text(encoding="utf-8")
    control = (ROOT / "scripts/s12gate2-run.sh").read_text(encoding="utf-8")
    probe_text = (ROOT / "db/tests/s12gate2_probe.py").read_text(encoding="utf-8")
    guard_text = (ROOT / "db/tests/s12gate2_guard.py").read_text(encoding="utf-8")
    env_text = (ROOT / "db/tests/s12gate2_env.py").read_text(encoding="utf-8")
    migrate = (ROOT / "db/scripts/migrate.sh").read_text(encoding="utf-8")
    assert "\\ir " not in runner
    assert 'cat "$MIG_DIR/$f"' in runner
    assert 'PYTHON="${PYTHON:-python3}"' not in runner
    assert 'PYTHON="${PYTHON:-python3}"' not in control
    assert "SAFE_PATH" in control
    assert "cleanup_partial_init" in control
    for token in (
        "_check_init_ledger",
        "expected_migration_checksums",
        "guard.existing",
        "validate_approval_record",
        "AGGREGATE_VIEWS",
        "TENANT_FUNCTIONS",
        "stage12_job_matching",
        "_retention_job",
        "retention_components_match",
        "_restore_aggregate_password",
        "P4Interrupted",
        "raw_chunks_after",
        "allow_existing=True",
    ):
        assert token in probe_text, f"probe lacks {token}"
    assert "shutil.which" not in guard_text
    assert '"/usr/bin/docker"' in guard_text
    assert "ALLOW_G2_TARGET_PORT" not in guard_text

    # W1: approval window, single-use consumption ledger, and audit events.
    for token in (
        "APPROVAL_MAX_AGE",
        "APPROVAL_FUTURE_SKEW",
        "APPROVAL_LEDGER_PATH",
        "consume_approval",
        "assert_approval_unconsumed",
        "record_approval_event",
    ):
        assert token in env_text, f"env module lacks {token}"
    assert "consume_approval" in probe_text, "probe lacks approval consumption"
    assert "approval_consumed" in probe_text, "probe lacks approval consumption evidence"
    assert "P4_RECOVERY_INSTRUCTION" in probe_text, "probe lacks the P4 recovery instruction"

    # W5: guard binds the approved PSQL_CMD; P3 covers the six new checks.
    assert "resolve_psql_cmd()" in guard_text, "guard does not bind the approved wrapper"
    for token in (
        "_verify_ledger",
        "_p2_summary",
        "aggregate-owner RLS policy is missing",
        "counter-rate helper has a PUBLIC grant",
        "tenant function does not pin its search_path",
        "default privileges expose internal tables",
    ):
        assert token in probe_text, f"probe lacks {token}"
    assert "password_restored" in control, "control script does not surface the P4 recovery hint"

    # W4: the migration-12 approval gate precedes the preflight and psql.
    assert "stage12_migration12_approval.py" in migrate
    assert "STAGE12_MIGRATION12_APPROVAL_FILE" in migrate
    gate_at = migrate.index("stage12_migration12_approval.py")
    preflight_at = migrate.index('"$ROOT/db/scripts/stage12-preflight.sh"')
    psql_at = migrate.index('"$PSQL_CMD" -X -v ON_ERROR_STOP=1 -f "$TMP"')
    assert gate_at < preflight_at < psql_at, "the approval gate does not precede the preflight"
    assert migrate.count("--strict-url") == 1
    assert 'if [ "$TARGET" = "stage11" ]; then' in migrate
    assert '"$ROOT/db/scripts/stage11-preflight.sh"' in migrate
    assert 'LOCK_KEY="nms-migrations-01-11"' in migrate
    assert "nms-migrations-01-12" not in migrate
    # Credentials must never reach a process argument list.
    assert '"$PSQL_CMD" "$DATABASE_URL"' not in migrate
    assert "stage12_passfile.py" in migrate
    assert 'eval "$PG_EXPORTS"' in migrate
    assert "unset DATABASE_URL" in migrate
    passfile_text = (ROOT / "db/tests/stage12_passfile.py").read_text(encoding="utf-8")
    assert "PGPASSFILE" in passfile_text
    assert "O_TRUNC" not in passfile_text
    assert "O_EXCL" in passfile_text
    assert "O_NOFOLLOW" in passfile_text
    assert "O_NONBLOCK" in passfile_text
    assert "os.lstat" in passfile_text
    assert "st_dev" in passfile_text
    assert "st_ino" in passfile_text
    assert "st_nlink" in passfile_text
    assert "os.ftruncate" in passfile_text
    assert "_remove_created_passfile" in passfile_text
    assert "umask 077" in migrate
    assert "public.schema_migrations" in migrate


def main():
    tests = (
        ("wrapper integrity and mounts", test_wrapper_integrity_and_mounts),
        ("migration manifest", test_migration_manifest),
        ("runtime overrides", test_runtime_overrides),
        ("port guard matrix", test_port_guard_matrix),
        ("image identity", test_image_identity),
        ("approval content and freshness are separate", test_approval_content_and_freshness_are_separate),
        ("approval timestamp parser is strict and unique", test_approval_timestamp_parser_is_strict_and_unique),
        ("approval single-use ledger", test_approval_single_use_ledger),
        ("approval ledger fails closed", test_approval_ledger_fails_closed),
        ("ledger durability failure fails closed", test_ledger_durability_failure_fails_closed),
        ("ledger lock file refusals", test_ledger_lock_file_refusals),
        ("ledger lock descriptor is closed once", test_ledger_lock_descriptor_is_closed_once),
        ("static check declares the stale-temp helper", test_static_check_declares_the_stale_temp_helper),
        ("migration ledger verification is pure", test_ledger_verification_is_pure),
        ("P2 summary reports measured values", test_p2_summary_reports_measured_values),
        ("job matching supports both catalog keys", test_job_matching_supports_both_catalog_keys),
        ("retention components are checked exactly", test_retention_components_are_checked_exactly),
        ("migration-12 approval artifact", test_migration12_approval_artifact),
        ("passfile helper keeps credentials out of argv", test_passfile_helper_keeps_credentials_out_of_arguments),
        ("passfile helper handles restrictive umask", test_passfile_helper_handles_restrictive_umask),
        ("passfile helper preserves unsafe existing target", test_passfile_helper_preserves_unsafe_existing_target),
        ("passfile helper refuses hardlink target", test_passfile_helper_refuses_hardlink_target),
        ("passfile helper supports mktemp target", test_passfile_helper_supports_mktemp_target),
        ("passfile helper cleans up new target on initialization failure", test_passfile_helper_cleans_up_new_target_on_initialization_failure),
        ("passfile helper refuses identity mismatch", test_passfile_helper_refuses_identity_mismatch),
        ("passfile helper rejects malformed URLs", test_passfile_helper_rejects_malformed_urls),
        ("passfile helper stdin success", test_passfile_helper_cli_stdin_success),
        ("passfile helper stdin boundaries", test_passfile_helper_cli_stdin_boundaries),
        ("passfile helper stdin rejections", test_passfile_helper_cli_stdin_rejections),
        ("passfile helper path and flag failures", test_passfile_helper_cli_path_and_flag_failures),
        ("passfile helper rejects control characters in out path", test_passfile_helper_cli_rejects_control_characters_in_out_path),
        ("passfile helper FIFO destination does not block", test_passfile_helper_cli_fifo_destination_does_not_block),
        ("passfile helper environment mode compatibility", test_passfile_helper_cli_environment_mode_compatibility),
        ("evidence directory rules", test_evidence_directory_rules),
        ("signal-safe cleanup contract", test_signal_safe_cleanup_contract),
        ("stale temp cleanup is scoped", test_stale_temp_cleanup_is_scoped),
        ("stale temp sweep refuses unsafe entries", test_stale_temp_sweep_refuses_unsafe_entries),
        ("migrate sweep covers every created pattern", test_migrate_sweep_covers_every_created_pattern),
        ("freshness is enforced only for starting work", test_freshness_is_enforced_only_for_starting_work),
        ("ledger read is descriptor-based and durable", test_ledger_read_is_descriptor_based_and_durable),
        ("documentation matches the enforced approval behaviour", test_documentation_matches_the_enforced_approval_behaviour),
        ("source contracts", test_source_contracts),
    )
    for name, fn in tests:
        ok(name, fn)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
