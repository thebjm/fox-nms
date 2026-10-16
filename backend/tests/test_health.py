"""Backend health-contract tests (ASGI, no database, no network)."""
import os

from fastapi.testclient import TestClient

from app.main import app

EXPECTED_VERSION = os.environ.get("API_VERSION", "0.1.0-phase1")

client = TestClient(app)


def test_healthz():
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "api", "version": EXPECTED_VERSION}


def test_readyz():
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ready",
        "version": EXPECTED_VERSION,
        "checks": {"config": "ok"},
    }


def test_metrics():
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "text/plain" in r.headers["content-type"]
    assert f'nms_api_info{{app_version="{EXPECTED_VERSION}"}} 1' in r.text


def test_api_v1_health():
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "api_version": "v1",
        "app_version": EXPECTED_VERSION,
    }


def test_docs_and_openapi_version():
    r = client.get("/api/docs")
    assert r.status_code == 200
    spec = client.get("/api/openapi.json")
    assert spec.status_code == 200
    body = spec.json()
    assert body["info"]["version"] == EXPECTED_VERSION
    assert "/api/v1/health" in body["paths"]
