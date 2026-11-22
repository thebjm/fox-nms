"""
Device inventory schema and deterministic in-memory demo records.

This module is purely offline / prototype. Records are in-memory and
reset whenever the process restarts. No database, no persistence,
no authentication, no tenant isolation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4
from typing import Optional

from pydantic import BaseModel, Field, validator


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

class Device(BaseModel):
    """Minimal device inventory record.

    ID uses stable string identifiers (e.g. "dev-001") for consistency
    with demo records and route parameters. No UUID format imposition.
    """

    id: str = Field(..., min_length=1, max_length=64)
    hostname: str = Field(..., min_length=1, max_length=64)
    mgmt_ip: str  # validated as IPv4 or IPv6 string
    device_type: str
    status: str = "active"
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    @validator("hostname")
    def _hostname_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("hostname must not be empty or whitespace-only")
        return v.strip()

    @validator("mgmt_ip")
    def _mgmt_ip_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("mgmt_ip must not be empty")
        return v.strip()

    @validator("device_type")
    def _device_type_from_set(cls, v: str) -> str:
        allowed = {"switch", "router", "firewall", "server", "ap", "load-balancer", "other"}
        if v not in allowed:
            raise ValueError(f"device_type must be one of {allowed}")
        return v

    @validator("status")
    def _status_from_set(cls, v: str) -> str:
        allowed = {"active", "unreachable", "pending", "retired"}
        if v not in allowed:
            raise ValueError(f"status must be one of {allowed}")
        return v


# ---------------------------------------------------------------------------
# Deterministic in-memory demo records
# (replace or extend as needed; records reset on process restart)
# ---------------------------------------------------------------------------

_DEMO_DEVICES: list[Device] = [
    Device(
        id="dev-001",
        hostname="nms-core-01",
        mgmt_ip="10.0.1.1",
        device_type="switch",
        status="active",
        created_at=datetime(2026, 1, 15, 10, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 1, 15, 10, 0, 0, tzinfo=UTC),
    ),
    Device(
        id="dev-002",
        hostname="nms-core-02",
        mgmt_ip="10.0.1.2",
        device_type="router",
        status="active",
        created_at=datetime(2026, 1, 16, 14, 30, 0, tzinfo=UTC),
        updated_at=datetime(2026, 1, 16, 14, 30, 0, tzinfo=UTC),
    ),
    Device(
        id="dev-003",
        hostname="nms-edge-01",
        mgmt_ip="10.0.2.1",
        device_type="firewall",
        status="unreachable",
        last_seen_at=datetime(2026, 1, 15, 14, 0, 0, tzinfo=UTC),
        created_at=datetime(2026, 1, 15, 9, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 1, 15, 14, 0, 0, tzinfo=UTC),
    ),
    Device(
        id="dev-004",
        hostname="nms-edge-02",
        mgmt_ip="10.0.2.2",
        device_type="switch",
        status="active",
        created_at=datetime(2026, 2, 1, 8, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 2, 1, 8, 0, 0, tzinfo=UTC),
    ),
    Device(
        id="dev-005",
        hostname="nms-app-01",
        mgmt_ip="10.0.3.1",
        device_type="server",
        status="active",
        created_at=datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC),
        updated_at=datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC),
    ),
]

# Expose for convenient import in tests / main.py
__all__ = ["Device", "DeviceListResponse", "DeviceDetailsResponse", "devices"]


def devices() -> list[Device]:
    """Return the current in-memory device list."""
    return _DEMO_DEVICES


class DeviceListResponse(BaseModel):
    """Envelope for the list endpoint."""

    data: list[Device]
    total: int
    page: int
    page_size: int


class DeviceDetailsResponse(BaseModel):
    """Envelope for the detail endpoint."""

    data: Device