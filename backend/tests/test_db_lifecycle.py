"""Unit tests for the explicit-mode PostgreSQL connection infrastructure.

All pool/connection objects are mocked. No PostgreSQL instance is contacted.
"""

from __future__ import annotations

import logging

import pytest
from fastapi import HTTPException

from app import db
from app.config import Settings


class FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params=None):
        self.query = query

    def fetchone(self):
        return (1,)


class FakeConnection:
    def __init__(self):
        self.rollback_count = 0
        self.closed = False

    def cursor(self):
        return FakeCursor()

    def rollback(self):
        self.rollback_count += 1

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakePool:
    instances = []

    def __init__(self, conninfo, min_size, max_size, open=True):
        self.conninfo = conninfo
        self.min_size = min_size
        self.max_size = max_size
        self.open_called = open
        self.closed = False
        self.connections = []
        FakePool.instances.append(self)

    def connection(self):
        conn = FakeConnection()
        return conn

    def getconn(self):
        conn = FakeConnection()
        self.connections.append(conn)
        return conn

    def putconn(self, conn):
        conn.returned = True

    def close(self):
        self.closed = True


def _settings(enabled=False, url="postgresql://u:p@db.example:5432/nms", cap=None):
    return Settings(
        database_enabled=enabled,
        database_url=url,
        db_pool_min_size=1,
        db_pool_max_size=5,
    )


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    db.close_pool()
    FakePool.instances.clear()
    monkeypatch.setattr(db, "ConnectionPool", FakePool)
    monkeypatch.setattr(db, "settings", _settings(False))
    yield
    db.close_pool()


def test_disabled_mode_no_pool_no_connection(monkeypatch):
    assert db.init_pool() is None
    assert db.get_pool() is None
    assert FakePool.instances == []


def test_disabled_mode_dependency_rejects():
    from app.deps import get_db_connection

    gen = get_db_connection()
    with pytest.raises(HTTPException) as exc:
        next(gen)
    assert exc.value.status_code == 503


def test_invalid_database_enabled_value_rejected(monkeypatch):
    for bad in ("yes", "1", "maybe", ""):
        monkeypatch.setenv("DATABASE_ENABLED", bad)
        with pytest.raises(ValueError, match="DATABASE_ENABLED"):
            Settings()


def test_enabled_without_url_fails(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True, url=""))
    with pytest.raises(db.DatabaseConfigurationError, match="DATABASE_URL"):
        db.init_pool()
    assert FakePool.instances == []


def test_enabled_failed_connectivity_fails_safely(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True))

    class BrokenPool(FakePool):
        def connection(self):
            raise OSError("connection refused")

    monkeypatch.setattr(db, "ConnectionPool", BrokenPool)
    with pytest.raises(db.DatabaseUnavailableError) as exc:
        db.init_pool()
    assert "connection refused" not in str(exc.value)
    assert db.get_pool() is None


def test_successful_init_creates_one_bounded_pool(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True))
    pool = db.init_pool()
    assert isinstance(pool, FakePool)
    assert len(FakePool.instances) == 1
    assert (pool.min_size, pool.max_size) == (1, 5)


def test_duplicate_initialization_prevented(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True))
    first = db.init_pool()
    second = db.init_pool()
    assert first is second
    assert len(FakePool.instances) == 1


def test_shutdown_closes_pool(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True))
    pool = db.init_pool()
    db.close_pool()
    assert pool.closed is True
    assert db.get_pool() is None


def test_connection_returned_and_rolled_back(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True))
    pool = db.init_pool()
    with db.connection() as conn:
        assert conn in pool.connections
    assert getattr(conn, "returned", False) is True
    assert conn.rollback_count == 1


def test_exception_triggers_rollback_and_return(monkeypatch):
    monkeypatch.setattr(db, "settings", _settings(True))
    pool = db.init_pool()
    with pytest.raises(RuntimeError):
        with db.connection() as conn:
            raise RuntimeError("boom")
    assert conn.rollback_count == 1
    assert getattr(conn, "returned", False) is True


def test_credentials_absent_from_logs_and_errors(monkeypatch, caplog):
    monkeypatch.setattr(db, "settings", _settings(True, url="postgresql://user:SECRET_VALUE@db/nms"))

    class BrokenPool(FakePool):
        def connection(self):
            raise OSError("SECRET_VALUE in message")

    monkeypatch.setattr(db, "ConnectionPool", BrokenPool)
    with caplog.at_level(logging.ERROR):
        with pytest.raises(db.DatabaseUnavailableError) as exc:
            db.init_pool()
    assert "SECRET_VALUE" not in str(exc.value)
    assert "SECRET_VALUE" not in caplog.text


def test_existing_phase1_endpoints_still_work():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200
