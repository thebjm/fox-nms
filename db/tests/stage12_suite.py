#!/usr/bin/env python3
"""Single supported Stage 12 test-suite entrypoint.

Every test named in stage12_tests.manifest is executed in a fresh bootstrap
subprocess. The bootstrap enforces the guard before importing the test module.
Child environments are constructed explicitly and never inherit the main
database URL or credentials.

Runner-failure mode requires an explicit mode argument plus a validated
approval file. The parent captures a read-only main-database fingerprint
before the tests and always attempts the post-check in a finally block. An
unavailable or inconclusive comparison is a failure. See
stage12_fingerprint.py for the exact coverage and limitations.

Every subprocess is bounded: the parent preflight runs under a
PREFLIGHT_TIMEOUT_SECONDS timeout, each test runs under TEST_TIMEOUT_SECONDS,
and a timed-out child is terminated as a process group (SIGTERM, then SIGKILL
after TERMINATION_GRACE_SECONDS). A child failure, timeout, or exception never
skips the main-database post-check.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ROOT = TESTS_DIR.parents[1]
MANIFEST = TESTS_DIR / "stage12_tests.manifest"
BOOTSTRAP = TESTS_DIR / "stage12_bootstrap.py"
ENV_FILE = ROOT / ".env.stage12-test"
PREFLIGHT = ROOT / "db" / "scripts" / "stage12-preflight.sh"
PREFLIGHT_TIMEOUT_SECONDS = 300
TEST_TIMEOUT_SECONDS = 1800
TERMINATION_GRACE_SECONDS = 10

sys.path.insert(0, str(TESTS_DIR))
import stage12_env  # noqa: E402
import stage12_fingerprint  # noqa: E402


def fail(message: str) -> int:
    print(f"stage12-suite: refused: {message}", file=sys.stderr)
    return 2


@dataclass(frozen=True)
class BoundedRunResult:
    returncode: int | None
    stdout: str | None
    stderr: str | None
    timed_out: bool
    spawn_failed: bool


def terminate_process_group(proc: subprocess.Popen) -> None:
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


def run_bounded(
    command: list[str],
    *,
    env: dict[str, str],
    cwd: str | None = None,
    timeout: int,
    capture: bool = False,
) -> BoundedRunResult:
    try:
        proc = subprocess.Popen(
            command,
            env=env,
            cwd=cwd,
            start_new_session=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
            text=capture,
        )
    except OSError:
        return BoundedRunResult(None, None, None, timed_out=False, spawn_failed=True)
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        terminate_process_group(proc)
        try:
            stdout, stderr = proc.communicate(timeout=TERMINATION_GRACE_SECONDS)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            stdout, stderr = None, None
    return BoundedRunResult(
        proc.returncode, stdout, stderr, timed_out=timed_out, spawn_failed=False
    )


def parse_args(argv: list[str]) -> tuple[str, str | None] | None:
    mode = ""
    approval_file = ""
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("--mode", "--approval-file"):
            if index + 1 >= len(argv):
                fail(f"{arg} requires a value")
                return None
            value = argv[index + 1]
            if arg == "--mode":
                if mode:
                    fail("duplicate --mode")
                    return None
                mode = value
            else:
                if approval_file:
                    fail("duplicate --approval-file")
                    return None
                approval_file = value
            index += 2
        else:
            fail(f"unknown argument: {arg}")
            return None
    if not mode:
        fail("--mode is required")
        return None
    if mode not in stage12_env.VALID_MODES:
        fail("invalid mode")
        return None
    if approval_file and mode != "runner-failure":
        fail("--approval-file is only valid for runner-failure")
        return None
    return mode, approval_file or None


def preflight_env() -> dict[str, str]:
    return {
        key: os.environ[key]
        for key in stage12_env.BASE_ENV_KEYS
        if key in os.environ
    }


def run_parent_preflight(mode: str, approval_path: Path | None) -> int:
    command = [str(PREFLIGHT), "--mode", mode, "--phase", "full"]
    if approval_path is not None:
        command.extend(["--approval-file", str(approval_path)])
    result = run_bounded(
        command,
        env=preflight_env(),
        timeout=PREFLIGHT_TIMEOUT_SECONDS,
        capture=True,
    )
    if result.spawn_failed:
        return fail("parent preflight could not be executed")
    if result.timed_out:
        return fail(
            f"parent preflight exceeded the {PREFLIGHT_TIMEOUT_SECONDS}s timeout"
        )
    if result.returncode != 0:
        if result.stderr:
            sys.stderr.write(result.stderr)
        return fail("parent preflight refused; no tests were run")
    return 0


def run_test(name: str, mode: str, child_env: dict[str, str], approval_path: Path | None) -> int:
    command = [
        sys.executable,
        str(BOOTSTRAP),
        "--mode",
        mode,
        "--test",
        name,
    ]
    if approval_path is not None:
        command.extend(["--approval-file", str(approval_path)])
    result = run_bounded(
        command,
        env=child_env,
        cwd=str(ROOT),
        timeout=TEST_TIMEOUT_SECONDS,
    )
    if result.spawn_failed:
        return 1
    if result.timed_out:
        print(
            f"stage12-suite: test timed out after {TEST_TIMEOUT_SECONDS}s: {name}",
            file=sys.stderr,
        )
        return 1
    return result.returncode if result.returncode is not None else 1


def main(argv: list[str]) -> int:
    parsed = parse_args(argv)
    if parsed is None:
        return 2
    mode, approval_arg = parsed

    try:
        entries = stage12_env.parse_manifest(MANIFEST, TESTS_DIR)
    except stage12_env.Stage12Error as exc:
        return fail(str(exc))

    approval_path: Path | None = None
    try:
        if mode == "runner-failure":
            approval_path = stage12_env.resolve_approval_path(approval_arg)
            stage12_env.validate_approval_file(approval_path)
        config = stage12_env.validate_env_values(stage12_env.load_env_file(ENV_FILE))
        child_env = stage12_env.build_child_env(
            os.environ,
            mode,
            config,
            approval_file=approval_path,
        )
    except stage12_env.Stage12Error as exc:
        return fail(str(exc))

    status = run_parent_preflight(mode, approval_path)
    if status != 0:
        return status

    if mode == "runner-failure":
        try:
            before = stage12_fingerprint.capture_fingerprint(config.main_url)
        except stage12_fingerprint.FingerprintError as exc:
            return fail(str(exc))

        test_status = 0
        post: stage12_fingerprint.FingerprintResult | None = None
        post_error: stage12_fingerprint.FingerprintError | None = None
        try:
            for name in entries:
                print(f"stage12-suite: running {name} ({mode})", flush=True)
                test_status = run_test(name, mode, child_env, approval_path)
                if test_status != 0:
                    break
        except Exception:
            test_status = 1
        finally:
            try:
                post = stage12_fingerprint.capture_fingerprint(config.main_url)
            except stage12_fingerprint.FingerprintError as exc:
                post_error = exc

        if post_error is not None:
            return fail(f"post-check failed: {post_error}")
        if post is None:
            return fail("post-check failed: no fingerprint result")
        try:
            stage12_fingerprint.compare_fingerprints(before.digest, post.digest)
        except stage12_fingerprint.FingerprintError as exc:
            return fail(str(exc))
        print("stage12-suite: main-database fingerprint unchanged", flush=True)
        if test_status != 0:
            return test_status
        return 0

    for name in entries:
        print(f"stage12-suite: running {name} ({mode})", flush=True)
        status = run_test(name, mode, child_env, approval_path)
        if status != 0:
            return status
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
