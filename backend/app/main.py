"""NMS Phase 1 API shell: health endpoints only.

No tenant-table access, no authentication, no database clients.
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from .config import settings

app = FastAPI(
    title="NMS API",
    version=settings.api_version,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["GET"],
    allow_headers=["*"],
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
def api_health() -> dict:
    return {
        "status": "ok",
        "api_version": "v1",
        "app_version": settings.api_version,
    }
