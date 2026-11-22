#!/usr/bin/env python3
"""Owner-approval validator for the isolated Stage 12 migration-12 path.

This artifact is deliberately SEPARATE from the Gate 2 probe approval
``LOCAL-G2-RPROV01-001`` (see ``docs/STAGE_12_VERIFICATION_EVIDENCE.md`` §1.1).

- ``LOCAL-G2-RPROV01-001`` authorizes a disposable probe inside ``nms-s12gate2``
  only. It never authorizes a migration against ``nms_stage12_test``.
- This artifact authorizes migration-12 execution against the isolated
  ``nms_stage12_test`` database within its fresh 24-hour validity window. It is
  not consumed or tracked by a ledger, so the same fresh artifact may be
  validated by more than one invocation. It does not authorize production
  execution, refresh-policy registration, or backfill. True single-use is a
  separate Gate 2 ledger concern and is not enforced here.

The artifact is owner-supplied. This module never creates, edits, or infers
one, and it never prints file contents, credentials, or connection strings.
It only validates an existing artifact and fails closed on anything ambiguous.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_APPROVAL_PATH = ROOT / ".stage12-migration12-approval"
APPROVAL_MAX_BYTES = 4096
APPROVAL_MAX_AGE = timedelta(hours=24)
APPROVAL_FUTURE_SKEW = timedelta(minutes=5)
APPROVAL_DATABASE = "nms_stage12_test"
APPROVAL_SCOPE = "migration-12"
REQUIRED_KEYS = ("database", "scope", "approved_at", "approved_by")
_KEY_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_STAMP_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))"
)


class Stage12Migration12ApprovalError(RuntimeError):
    """Raised when the migration-12 approval artifact is missing or invalid."""


def _require(condition, message):
    if not condition:
        raise Stage12Migration12ApprovalError(message)


def _open_regular(path):
    """Open a regular, non-symlink, owner-only file and return its text."""
    path = Path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise Stage12Migration12ApprovalError(
            f"migration-12 approval artifact is missing or unreadable: {exc.strerror}"
        ) from exc
    try:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode), "migration-12 approval artifact is not a regular file")
        _require(info.st_uid == os.geteuid(), "migration-12 approval artifact owner mismatch")
        _require(
            info.st_mode & 0o077 == 0,
            "migration-12 approval artifact mode must be 0600 or stricter",
        )
        _require(info.st_size <= APPROVAL_MAX_BYTES, "migration-12 approval artifact is too large")
        with os.fdopen(fd, "r", encoding="utf-8", newline="") as handle:
            fd = -1
            return handle.read()
    except OSError as exc:
        raise Stage12Migration12ApprovalError(
            f"cannot read migration-12 approval artifact: {exc.strerror}"
        ) from exc
    finally:
        if fd >= 0:
            os.close(fd)


def parse_approval_text(text):
    """Parse the strict ``key=value`` artifact format."""
    values = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        _require("=" in line, f"line {number}: malformed assignment")
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        _require(_KEY_RE.fullmatch(key) is not None, f"line {number}: malformed key")
        _require(key not in values, f"line {number}: duplicate key")
        _require(value != "", f"line {number}: empty value")
        values[key] = value
    _require(
        set(values) == set(REQUIRED_KEYS),
        "migration-12 approval artifact key set mismatch",
    )
    return values


def validate_approval_text(text, now=None):
    """Validate artifact contents; return the parsed values on success."""
    values = parse_approval_text(text)
    _require(
        values["database"] == APPROVAL_DATABASE,
        f"migration-12 approval must target {APPROVAL_DATABASE}",
    )
    _require(values["scope"] == APPROVAL_SCOPE, "migration-12 approval scope mismatch")
    approved_by = values["approved_by"]
    _require(len(approved_by) <= 128, "migration-12 approver identity is too long")
    _require("\n" not in approved_by and "\r" not in approved_by, "malformed approver identity")
    match = _STAMP_RE.fullmatch(values["approved_at"])
    _require(match is not None, "migration-12 approval timestamp is malformed")
    try:
        stamp = datetime.fromisoformat(match.group(1).replace("Z", "+00:00"))
    except ValueError as exc:
        raise Stage12Migration12ApprovalError("migration-12 approval timestamp is malformed") from exc
    _require(stamp.tzinfo is not None, "migration-12 approval timestamp lacks timezone")
    _require(stamp.utcoffset().total_seconds() == 0, "migration-12 approval timestamp is not UTC")
    reference = datetime.now(timezone.utc) if now is None else now
    _require(
        stamp <= reference + APPROVAL_FUTURE_SKEW,
        "migration-12 approval timestamp is too far in the future",
    )
    _require(
        reference - stamp <= APPROVAL_MAX_AGE,
        "migration-12 approval timestamp is older than the validity window",
    )
    return values


def validate_approval_file(path=None, now=None):
    """Validate the owner approval artifact on disk."""
    path = Path(path or DEFAULT_APPROVAL_PATH)
    return validate_approval_text(_open_regular(path), now=now)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=str(DEFAULT_APPROVAL_PATH))
    args = parser.parse_args(argv)
    try:
        validate_approval_file(args.file)
    except Stage12Migration12ApprovalError as exc:
        print(f"stage12-migration12-approval: refused: {exc}", file=sys.stderr)
        return 2
    print("stage12-migration12-approval: valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
