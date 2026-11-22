#!/usr/bin/env python3
"""Owner-approval validator for isolated Stage 12 A/B schema preparation 01-11.

Validates an owner-supplied approval artifact for schema preparation.
Scope is fixed to schema-prepare-01-11. Database must match the selected A/B target.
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
DEFAULT_APPROVAL_PATH = ROOT / ".stage12-iso-schema-approval"
APPROVAL_MAX_BYTES = 4096
APPROVAL_MAX_AGE = timedelta(hours=24)
APPROVAL_FUTURE_SKEW = timedelta(minutes=5)
APPROVAL_SCOPE = "schema-prepare-01-11"
REQUIRED_KEYS = ("database", "scope", "approved_at", "approved_by")
_KEY_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_STAMP_RE = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))")

class ApprovalError(RuntimeError):
    pass

def _require(cond, msg):
    if not cond:
        raise ApprovalError(msg)

def _open_regular(path: Path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ApprovalError(f"approval artifact unreadable: {exc.strerror}") from exc
    try:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode), "artifact is not a regular file")
        _require(info.st_uid == os.geteuid(), "artifact owner mismatch")
        _require(info.st_mode & 0o077 == 0, "artifact mode must be 0600 or stricter")
        _require(info.st_size <= APPROVAL_MAX_BYTES, "artifact too large")
        with os.fdopen(fd, "r", encoding="utf-8", newline="") as h:
            fd = -1
            return h.read()
    finally:
        if fd >= 0:
            os.close(fd)

def parse_text(text: str):
    values = {}
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        _require("=" in line, f"line {n}: malformed assignment")
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip()
        _require(_KEY_RE.fullmatch(k) is not None, f"line {n}: malformed key")
        _require(k not in values, f"line {n}: duplicate key")
        _require(v != "", f"line {n}: empty value")
        values[k] = v
    _require(set(values) == set(REQUIRED_KEYS), "key set mismatch")
    return values

def validate_text(text: str, expected_db: str, now=None):
    values = parse_text(text)
    _require(values["scope"] == APPROVAL_SCOPE, f"scope must be {APPROVAL_SCOPE}")
    _require(values["database"] == expected_db, f"database must be {expected_db}")
    approved_by = values["approved_by"]
    _require(len(approved_by) > 0, "approver identity empty")
    _require(approved_by.strip() != "", "approver identity whitespace only")
    _require(len(approved_by) <= 128, "approver identity too long")
    _require("\n" not in approved_by and "\r" not in approved_by, "malformed approver")
    m = _STAMP_RE.fullmatch(values["approved_at"])
    _require(m is not None, "timestamp malformed")
    try:
        stamp = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ApprovalError("timestamp parse error") from exc
    _require(stamp.tzinfo is not None, "timestamp lacks timezone")
    _require(stamp.utcoffset().total_seconds() == 0, "timestamp not UTC")
    ref = datetime.now(timezone.utc) if now is None else now
    _require(stamp <= ref + APPROVAL_FUTURE_SKEW, "timestamp too far in future")
    _require(ref - stamp <= APPROVAL_MAX_AGE, "timestamp older than validity window")
    return values

def validate_file(path: Path, expected_db: str):
    txt = _open_regular(path)
    return validate_text(txt, expected_db)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default=str(DEFAULT_APPROVAL_PATH))
    parser.add_argument("--target", required=True, choices=["iso-a", "iso-b"])
    args = parser.parse_args(argv)
    db_map = {
        "iso-a": "nms_stage12_iso_a",
        "iso-b": "nms_stage12_iso_b",
    }
    expected_db = db_map[args.target]
    try:
        validate_file(Path(args.file), expected_db)
    except ApprovalError as exc:
        print(f"stage12-iso-schema-approval: refused: {exc}", file=sys.stderr)
        return 2
    print("stage12-iso-schema-approval: valid")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
