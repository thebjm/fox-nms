"""NMS Phase 1 API shell: health + device inventory (in-memory prototype).

No tenant-table access, no authentication, no database clients.

JWT authentication is wired into customer-facing API routes only.
Health, readiness and metrics endpoints remain publicly accessible.
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Query, Depends, Header
from typing import Optional
import jwt as jwt_lib
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.encoders import jsonable_encoder

from .config import settings
from .devices import Device, DeviceListResponse, DeviceDetailsResponse, devices
from .auth import verify_token
from . import db


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Manage the optional database pool without changing Phase 1 endpoints."""
    db.init_pool()
    try:
        yield
    finally:
        db.close_pool()


app = FastAPI(
    title="NMS API",
    version=settings.api_version,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["GET"],
    allow_headers=["*"],
)


async def get_current_user(
    authorization: str = Header(default=None),
):
    """Extract and verify JWT from Bearer token in Authorization header.

    Returns payload dict or raises HTTP_401_UNAUTHORIZED.
    Public endpoints must not call this dependency.
    Server-side JWT configuration failures (missing/invalid secret) return 503.
    """
    if authorization is None or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or malformed Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization[len("Bearer "):].strip()
    if not token:
        raise HTTPException(
            status_code=401,
            detail="Empty Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = verify_token(token)
        # Minimal validation: subject must be present.
        # Do NOT validate role/tenant claims — those are authorization (Stage 14B+).
        if payload.get("sub") is None:
            raise HTTPException(status_code=401, detail="Token missing 'sub' claim")
        return payload
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(
            status_code=503,
            detail="JWT configuration error: missing or invalid secret",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "service": "api", "version": settings.api_version}


@app.get("/readyz")
def readyz() -> dict:
    return {
        "status": "ready",
        "version": settings.api_version,
        "checks": {"config": "ok"},
    }


@app.get("/metrics", response_class=PlainTextResponse)
def metrics() -> str:
    return (
        "# HELP nms_api_info NMS API build info.\n"
        "# TYPE nms_api_info gauge\n"
        f'nms_api_info{{app_version="{settings.api_version}"}} 1\n'
    )


@app.get("/api/v1/health")
def api_health(
    current_user: dict = Depends(get_current_user),
) -> dict:
    return {
        "status": "ok",
        "api_version": "v1",
        "app_version": settings.api_version,
    }


# ---- device inventory (in-memory prototype, no DB) ----

DEFAULT_PAGE: int = 1
DEFAULT_PAGE_SIZE: int = 50
MAX_PAGE_SIZE: int = 200


def _filter_devices(
    devs: list[Device],
    *,
    status: Optional[str] = None,
    device_type: Optional[str] = None,
    hostname: Optional[str] = None,
) -> list[Device]:
    result = devs
    if status is not None:
        result = [d for d in result if d.status == status]
    if device_type is not None:
        result = [d for d in result if d.device_type == device_type]
    if hostname is not None:
        h = hostname.lower()
        result = [d for d in result if h in d.hostname.lower()]
    return result


@app.get("/api/v1/devices")
def device_list(
    page: int = Query(DEFAULT_PAGE, ge=1),
    current_user: dict = Depends(get_current_user),
    page_size: int = Query(DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    status: Optional[str] = Query(None),
    device_type: Optional[str] = Query(None),
    hostname: Optional[str] = Query(None),
) -> DeviceListResponse:
    devs = _filter_devices(devices(), status=status, device_type=device_type, hostname=hostname)
    total = len(devs)
    # simple offset‑based pagination (page is 1‑indexed)
    start = (page - 1) * page_size
    end = start + page_size
    page_data = devs[start:end]
    return DeviceListResponse(data=page_data, total=total, page=page, page_size=page_size)


@app.get("/api/v1/devices/{device_id}", response_model=DeviceDetailsResponse)
def device_detail(
    device_id: str,
    current_user: dict = Depends(get_current_user),
) -> DeviceDetailsResponse:
    """Return a single device by string ID, or raise 404."""
    for d in devices():
        if d.id == device_id:
            return DeviceDetailsResponse(data=d)
    raise HTTPException(status_code=404, detail="device not found")
