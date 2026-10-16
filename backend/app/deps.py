"""Phase 1 dependency stubs.

The database is intentionally NOT wired in Phase 1 (Stage 11 RLS / set_tenant
unapproved). Any future tenant-scoped dependency must raise through an
approved gate instead of reaching this stub.
"""
from fastapi import HTTPException


def db_not_wired() -> None:
    raise HTTPException(status_code=503, detail="database not wired in Phase 1 shell")
