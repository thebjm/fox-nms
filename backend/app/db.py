"""PostgreSQL connection infrastructure for explicit database-enabled mode.

This module owns a single bounded connection pool. It performs no schema,
table, catalog or data access. In database-disabled mode (the default) no
pool is created and no connection is attempted.

Credential safety: connection strings are never logged and are never included
in exception messages raised by this module.
"""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager
from typing import Iterator, Optional

from psycopg_pool import ConnectionPool

from .config import settings

logger = logging.getLogger("nms.db")

_pool: Optional[ConnectionPool] = None
_pool_lock = threading.Lock()


class DatabaseConfigurationError(RuntimeError):
    """Raised when database mode is enabled but configuration is invalid."""


class DatabaseUnavailableError(RuntimeError):
    """Raised when the database pool is unavailable or initialization fails."""


def is_enabled() -> bool:
    """Return whether database mode is explicitly enabled."""
    return bool(settings.database_enabled)


def init_pool() -> Optional[ConnectionPool]:
    """Create and open the single bounded pool when database mode is enabled.

    Returns None in database-disabled mode.  Duplicate initialization returns
    the existing pool rather than creating a second one.
    """
    global _pool
    if not is_enabled():
        return None

    with _pool_lock:
        if _pool is not None:
            return _pool

        url = settings.database_url
        if not url or not url.strip():
            raise DatabaseConfigurationError(
                "DATABASE_URL is required when DATABASE_ENABLED=true"
            )

        pool: Optional[ConnectionPool] = None
        try:
            pool = ConnectionPool(
                conninfo=url,
                min_size=settings.db_pool_min_size,
                max_size=settings.db_pool_max_size,
                open=True,
            )
            # Connection-level verification only. No catalog or table access.
            with pool.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    cur.fetchone()
        except Exception as exc:
            # Log only the exception type: psycopg messages may contain the DSN.
            logger.error("database pool initialization failed: %s", type(exc).__name__)
            if pool is not None:
                try:
                    pool.close()
                except Exception as close_exc:
                    logger.error("pool cleanup failed: %s", type(close_exc).__name__)
            raise DatabaseUnavailableError(
                "database connection could not be established"
            ) from None

        _pool = pool
        return _pool


def get_pool() -> Optional[ConnectionPool]:
    """Return the active pool, or None when database mode is disabled."""
    return _pool


def close_pool() -> None:
    """Close the active pool and clear module state. Safe to call repeatedly."""
    global _pool
    with _pool_lock:
        pool = _pool
        _pool = None
    if pool is not None:
        try:
            pool.close()
        except Exception as exc:
            logger.error("database pool shutdown failed: %s", type(exc).__name__)


@contextmanager
def connection() -> Iterator[object]:
    """Yield a pooled connection with guaranteed return and rollback.

    No write is committed implicitly: the connection is always rolled back
    before being returned to the pool. Callers must not rely on this helper
    for persistence.
    """
    pool = get_pool()
    if pool is None or not is_enabled():
        raise DatabaseUnavailableError(
            "database mode is disabled or the pool is not initialized"
        )
    conn = pool.getconn()
    try:
        yield conn
    finally:
        try:
            conn.rollback()
        finally:
            pool.putconn(conn)
