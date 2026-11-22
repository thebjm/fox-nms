#!/usr/bin/env python3
"""Load exactly one approved Stage 12 test after guard enforcement.

The bootstrap is a subprocess entrypoint used only by stage12_suite.py. It
validates its arguments against the explicit manifest, selects the guard mode
before importing stage12_guard, and only then imports the test module. Test
modules are expected to execute their checks at import time, matching the
existing Stage 11 test style.
"""
from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
MANIFEST = TESTS_DIR / "stage12_tests.manifest"

sys.path.insert(0, str(TESTS_DIR))
import stage12_env  # noqa: E402


def fail(message: str) -> int:
    print(f"stage12-bootstrap: refused: {message}", file=sys.stderr)
    return 2


def parse_args(argv: list[str]) -> tuple[str, str, str | None] | None:
    mode = ""
    test = ""
    approval_file = ""
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("--mode", "--test", "--approval-file"):
            if index + 1 >= len(argv):
                fail(f"{arg} requires a value")
                return None
            value = argv[index + 1]
            if arg == "--mode":
                if mode:
                    fail("duplicate --mode")
                    return None
                mode = value
            elif arg == "--test":
                if test:
                    fail("duplicate --test")
                    return None
                test = value
            else:
                if approval_file:
                    fail("duplicate --approval-file")
                    return None
                approval_file = value
            index += 2
        else:
            fail(f"unknown argument: {arg}")
            return None
    if not mode or not test:
        fail("both --mode and --test are required")
        return None
    if mode not in stage12_env.VALID_MODES:
        fail("invalid mode")
        return None
    if approval_file and mode != "runner-failure":
        fail("--approval-file is only valid for runner-failure")
        return None
    return mode, test, approval_file or None


def main(argv: list[str]) -> int:
    parsed = parse_args(argv)
    if parsed is None:
        return 2
    mode, test, approval_file = parsed
    try:
        entries = stage12_env.parse_manifest(MANIFEST, TESTS_DIR)
        if test not in entries:
            return fail("test is not listed in the approved manifest")
        test_path = stage12_env.resolve_manifest_test(test, TESTS_DIR)
        approval_path = None
        if approval_file is not None:
            approval_path = stage12_env.resolve_approval_path(approval_file)
    except stage12_env.Stage12Error as exc:
        return fail(str(exc))

    os.environ["STAGE12_GUARD_MODE"] = mode
    os.environ.pop("STAGE12_MAIN_DATABASE_URL", None)
    if approval_path is not None:
        os.environ["STAGE12_APPROVAL_FILE"] = str(approval_path)
    else:
        os.environ.pop("STAGE12_APPROVAL_FILE", None)

    try:
        guard = importlib.import_module("stage12_guard")
    except stage12_env.Stage12Error as exc:
        return fail(str(exc))
    if guard.enforced_mode() != mode:
        return fail("guard mode does not match the bootstrap request")
    try:
        guard.enforce(mode, approval_file=str(approval_path) if approval_path else None)
    except stage12_env.Stage12Error as exc:
        return fail(str(exc))

    module_name = f"_stage12_test_{test_path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, test_path)
    if spec is None or spec.loader is None:
        return fail("cannot load approved test module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        return 1
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        print(
            f"stage12-bootstrap: test raised {type(exc).__name__}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
