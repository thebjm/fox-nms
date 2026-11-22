#!/usr/bin/env python3
"""Write a mode-0600 libpq passfile from a database URL.

The URL is read from the ``DATABASE_URL`` environment variable by default, or
from stdin with ``--url-stdin``. It is never passed on the command line, so the
password never appears in process arguments, shell history, or logs. The
generated passfile is written with ``O_NOFOLLOW``, owner-only, and contains the
libpq ``host:port:database:user:password`` line with ``:`` and ``\\`` escaped
as libpq requires.

The target may be a new path or an existing empty caller-created file such as
one from ``mktemp``. Existing targets must already be regular files, owned by
the effective user, single-link, and mode 0600; they are validated before any
truncation or writing. Newly created targets are exclusively created,
validated, chmodded to 0600, revalidated, and only then written.

Path safety is deliberately scoped. ``O_NOFOLLOW`` protects only the final path
component, so parent-directory symlinks are not resolved. The preliminary
``lstat``, nonblocking existing-target open, descriptor identity comparison, and
descriptor checks reduce but do not eliminate filesystem races. Newly created
files are removed on failure only while the path still identifies the created
inode. ``O_NONBLOCK`` mitigates FIFO replacement blocking where supported but
does not guarantee safe, nonblocking behavior for every possible device node.
A failure after truncating an existing safe target is not guaranteed to restore
its previous contents.

This helper performs no network access and no database access.
"""
from __future__ import annotations

import argparse
import os
import shlex
import stat
import sys
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

ALLOWED_HOSTS = ("127.0.0.1", "localhost", "::1")
# Only libpq options that can be expressed as environment variables are
# accepted; anything else is refused rather than silently dropped.
QUERY_TO_ENV = {
    "sslmode": "PGSSLMODE",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "application_name": "PGAPPNAME",
}
CONNINFO_KEYS = (
    ("host", "PGHOST"),
    ("port", "PGPORT"),
    ("dbname", "PGDATABASE"),
    ("user", "PGUSER"),
    ("passfile", "PGPASSFILE"),
    ("sslmode", "PGSSLMODE"),
    ("connect_timeout", "PGCONNECT_TIMEOUT"),
    ("application_name", "PGAPPNAME"),
)
MAX_URL_BYTES = 8192


class PassfileError(RuntimeError):
    """Raised when a passfile cannot be produced safely."""


def _require(condition, message):
    if not condition:
        raise PassfileError(message)


def _require_single_line(value, label):
    _require(
        "\n" not in value and "\r" not in value and "\x00" not in value,
        f"{label} contains a control character",
    )


def _escape(value):
    return value.replace("\\", "\\\\").replace(":", "\\:")


def _validated_passfile_path(path):
    path = Path(path)
    _require_single_line(str(path), "passfile path")
    return path


def _require_passfile_identity(info):
    _require(stat.S_ISREG(info.st_mode), "passfile is not a regular file")
    _require(info.st_uid == os.geteuid(), "passfile owner mismatch")
    _require(info.st_nlink == 1, "passfile has an unsafe link count")


def _require_safe_passfile(info):
    _require_passfile_identity(info)
    _require(stat.S_IMODE(info.st_mode) == 0o600, "passfile mode is not 0600")


def _require_same_file(expected, opened):
    _require(
        opened.st_dev == expected.st_dev and opened.st_ino == expected.st_ino,
        "cannot create passfile: target changed during open",
    )


def _remove_created_passfile(path, fd):
    try:
        opened = os.fstat(fd)
        current = os.lstat(path)
    except OSError:
        return
    if (
        stat.S_ISREG(current.st_mode)
        and current.st_dev == opened.st_dev
        and current.st_ino == opened.st_ino
    ):
        try:
            os.unlink(path)
        except OSError:
            pass


def read_url_from_stdin(stream=None):
    """Read one URL from binary stdin, bounded by MAX_URL_BYTES."""
    stream = sys.stdin.buffer if stream is None else stream
    try:
        data = stream.read(MAX_URL_BYTES + 1)
    except OSError as exc:
        raise PassfileError("cannot read DATABASE_URL from stdin") from exc
    _require(isinstance(data, (bytes, bytearray)), "DATABASE_URL input must be bytes")
    data = bytes(data)
    _require(len(data) > 0, "DATABASE_URL is missing")
    _require(len(data) <= MAX_URL_BYTES, "DATABASE_URL is too long")
    _require(b"\x00" not in data, "DATABASE_URL contains a NUL byte")
    _require(b"\r" not in data, "DATABASE_URL contains a carriage return")
    _require(b"\n" not in data, "DATABASE_URL contains a newline")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PassfileError("DATABASE_URL is not valid UTF-8") from exc


def parse_database_url(url):
    """Return (host, port, database, user, password, env_overrides)."""
    _require(isinstance(url, str) and url != "", "DATABASE_URL is missing")
    try:
        encoded = url.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PassfileError("DATABASE_URL is not valid UTF-8") from exc
    _require(len(encoded) <= MAX_URL_BYTES, "DATABASE_URL is too long")
    _require("\x00" not in url, "DATABASE_URL contains a NUL byte")
    _require("\r" not in url, "DATABASE_URL contains a carriage return")
    _require("\n" not in url, "DATABASE_URL contains a newline")
    _require("postgresql" in url.split("://", 1)[0], "DATABASE_URL must be a postgresql URL")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        # The offending URL and any credential inside it are never echoed.
        raise PassfileError("DATABASE_URL is malformed") from exc
    _require(parsed.scheme in ("postgresql", "postgres"), "DATABASE_URL scheme must be postgresql")
    _require(host is not None, "DATABASE_URL host is missing")
    _require(host in ALLOWED_HOSTS, "DATABASE_URL host must be a local loopback address")
    _require(port is not None, "DATABASE_URL port is missing")
    _require(parsed.username is not None, "DATABASE_URL user is missing")
    _require(parsed.password is not None, "DATABASE_URL password is missing")
    database = unquote(parsed.path.lstrip("/"))
    _require(database != "", "DATABASE_URL database is missing")
    _require(parsed.fragment == "", "DATABASE_URL must not contain a fragment")
    user = unquote(parsed.username)
    password = unquote(parsed.password)
    for value in (host, str(port), database, user, password):
        _require_single_line(value, "DATABASE_URL")
    overrides = {}
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        target = QUERY_TO_ENV.get(key)
        _require(target is not None, "DATABASE_URL contains an unsupported query parameter")
        _require_single_line(value, "DATABASE_URL")
        overrides[target] = value
    return (
        host,
        str(port),
        database,
        user,
        password,
        overrides,
    )


def write_passfile(path, url):
    """Write the passfile for ``url`` and return the libpq environment mapping."""
    path = _validated_passfile_path(path)
    host, port, database, user, password, overrides = parse_database_url(url)
    nofollow = getattr(os, "O_NOFOLLOW", None)
    _require(nofollow is not None, "O_NOFOLLOW is not supported")

    created = False
    existing = None
    try:
        fd = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow,
            0o600,
        )
        created = True
    except FileExistsError:
        try:
            existing = os.lstat(path)
        except OSError as exc:
            raise PassfileError(f"cannot create passfile: {exc.strerror}") from exc
        _require(
            stat.S_ISREG(existing.st_mode),
            "cannot create passfile: target is not a regular file",
        )
        nonblock = getattr(os, "O_NONBLOCK", None)
        _require(
            nonblock is not None,
            "cannot create passfile: O_NONBLOCK is not supported for existing targets",
        )
        try:
            fd = os.open(path, os.O_WRONLY | nofollow | nonblock)
        except OSError as exc:
            raise PassfileError(f"cannot create passfile: {exc.strerror}") from exc
    except OSError as exc:
        raise PassfileError(f"cannot create passfile: {exc.strerror}") from exc

    success = False
    try:
        info = os.fstat(fd)
        if not created:
            _require(existing is not None, "cannot create passfile: target state is missing")
            _require_same_file(existing, info)
        _require_passfile_identity(info)
        if created:
            os.fchmod(fd, 0o600)
            _require_safe_passfile(os.fstat(fd))
        else:
            _require_safe_passfile(info)

        os.ftruncate(fd, 0)

        line = f"{_escape(host)}:{_escape(port)}:{_escape(database)}:{_escape(user)}:{_escape(password)}\n"
        data = line.encode("utf-8")
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            _require(written > 0, "cannot write passfile")
            view = view[written:]
        _require_safe_passfile(os.fstat(fd))
        success = True
    except PassfileError:
        raise
    except OSError as exc:
        raise PassfileError(f"cannot write passfile: {exc.strerror}") from exc
    finally:
        if created and not success:
            _remove_created_passfile(path, fd)
        os.close(fd)
    environment = {
        "PGHOST": host,
        "PGPORT": port,
        "PGUSER": user,
        "PGDATABASE": database,
        "PGPASSFILE": str(path),
    }
    environment.update(overrides)
    return environment


def shell_exports(environment):
    """Return shell-safe export lines. The password is never included."""
    return "\n".join(
        f"export {key}={shlex.quote(environment[key])}" for key in sorted(environment)
    )


def _conninfo_quote(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def conninfo(environment):
    """Return a password-free libpq conninfo string."""
    return " ".join(
        f"{key}={_conninfo_quote(environment[var])}"
        for key, var in CONNINFO_KEYS
        if var in environment
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="passfile path to create (mode 0600)")
    parser.add_argument(
        "--url-stdin",
        action="store_true",
        help="read the database URL from stdin instead of DATABASE_URL",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--shell", action="store_true", help="print shell export lines for libpq")
    output.add_argument("--conninfo", action="store_true", help="print password-free libpq conninfo")
    args = parser.parse_args(argv)
    try:
        url = read_url_from_stdin() if args.url_stdin else os.environ.get("DATABASE_URL", "")
        environment = write_passfile(args.out, url)
    except PassfileError as exc:
        print(f"stage12-passfile: refused: {exc}", file=sys.stderr)
        return 2
    if args.shell:
        print(shell_exports(environment))
    elif args.conninfo:
        print(conninfo(environment))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
