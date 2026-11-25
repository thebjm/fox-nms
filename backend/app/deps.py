"""Phase 1 dependency stubs plus the optional database connection dependency.

Database mode is explicit (DATABASE_ENABLED). No endpoint is connected to the
database dependency; this module only provides infrastructure for future use.
"""
from fastapi import HTTPException

from . import db


def db_not_wired() -> None:
    """Legacy Phase 1 stub. Kept unchanged for compatibility."""
    raise HTTPException(status_code=503, detail="database not wired in Phase 1 shell")


def get_db_connection():
    """Yield a pooled connection only in database-enabled mode.

    In database-disabled mode this fails closed with HTTP 503. Connections are
    always rolled back and returned to the pool; no write is auto-committed.
    """
    if not db.is_enabled() or db.get_pool() is None:
        raise HTTPException(status_code=503, detail="database access unavailable")
    try:
        with db.connection() as conn:
            yield conn
    except db.DatabaseUnavailableError:
        raise HTTPException(status_code=503, detail="database access unavailable")
