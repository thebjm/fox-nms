#!/usr/bin/env python3
"""Remove stale, secret-bearing temporary files with fail-closed checks.

The Stage 12 migration runner writes a mode-0600 libpq passfile that contains
the database password. A run interrupted by SIGKILL or a power loss cannot
run its cleanup trap, so the next run reclaims the residue before it creates
its own secret.

Safety rules enforced here:

* a matching entry that is a symlink, a directory, or any non-regular file is
  REFUSED, never followed and never deleted;
* a matching entry owned by another user, or whose mode is not exactly 0600,
  is REFUSED, never deleted;
* file contents are never read, copied, or printed; only file names are
  reported;
* any refusal makes the caller fail closed.
"""
from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path

REQUIRED_MODE = 0o600


class StaleTempError(RuntimeError):
    """Raised when a matching entry is unsafe and must not be deleted."""


def inspect_candidate(path):
    """Raise StaleTempError unless the path is a safe-to-delete regular file."""
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise StaleTempError(f"stale temp path is a symlink: {Path(path).name}")
    if not stat.S_ISREG(info.st_mode):
        raise StaleTempError(f"stale temp path is not a regular file: {Path(path).name}")
    if info.st_uid != os.geteuid():
        raise StaleTempError(f"stale temp path has a foreign owner: {Path(path).name}")
    if stat.S_IMODE(info.st_mode) != REQUIRED_MODE:
        raise StaleTempError(f"stale temp path has unsafe permissions: {Path(path).name}")
    return True


def sweep(root, patterns):
    """Delete stale temp files matching patterns; refuse unsafe entries.

    Returns the list of removed file names. A refusal raises StaleTempError
    and leaves the offending entry in place.
    """
    root = Path(root)
    removed = []
    for pattern in patterns:
        for path in sorted(root.glob(pattern)):
            if not path.exists() and not path.is_symlink():
                continue
            inspect_candidate(path)
            os.unlink(path)
            removed.append(path.name)
    return removed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="directory that holds the stale temp files")
    parser.add_argument(
        "--pattern",
        action="append",
        default=[],
        help="glob pattern of a stale temp file to reclaim (repeatable)",
    )
    args = parser.parse_args(argv)
    if not args.pattern:
        print("stage12-stale-temps: refused: at least one --pattern is required", file=sys.stderr)
        return 2
    try:
        removed = sweep(args.root, args.pattern)
    except StaleTempError as exc:
        print(f"stage12-stale-temps: refused: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(
            f"stage12-stale-temps: refused: cannot reclaim stale temp files: {exc.strerror}",
            file=sys.stderr,
        )
        return 2
    for name in removed:
        print(f"stage12-stale-temps: removed stale temp file: {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
