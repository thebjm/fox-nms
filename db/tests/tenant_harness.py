#!/usr/bin/env python3
"""Stage 11 tenant harness: role connections, HMAC context, key provisioning.

Test-only HMAC material (bytes(range(32))) and the test logins' passwords are
accepted only inside the disposable Stage 11 database. Importing this module
runs the isolation guard first (fail-closed).
"""
import hashlib
import hmac
import os
import time
import urllib.parse
from contextlib import contextmanager

import psycopg

import stage11_guard

stage11_guard.enforce()

TEST_KEY = bytes(range(32))
TEST_KEY_HEX = TEST_KEY.hex()
API_ROLE = "nms_api"
WORKER_ROLE = "nms_worker"
API_PASSWORD = "nms-test-only-change-me"
WORKER_PASSWORD = "nms-test-only-change-me"
WINDOW_SECONDS = 300
GUC_KEYS = (
    "app.tenant.key_id",
    "app.tenant.org_id",
    "app.tenant.site_id",
    "app.tenant.time_window",
    "app.tenant.pid",
    "app.tenant.signature",
)


def key_id_for(org_id):
    return f"ak-{org_id}"


def current_window():
    return int(time.time() // WINDOW_SECONDS)


def canonical(key_id, org_id, site_id, window, pid):
    canonical_text = (
        f"{key_id}\x1f{org_id}\x1f{site_id or ''}\x1f{window}\x1f{pid}\x1f\x1f"
    )
    return canonical_text.encode("utf-8")


def sign(key_id, org_id, site_id, window, pid, secret=TEST_KEY):
    return hmac.new(secret, canonical(key_id, org_id, site_id, window, pid), hashlib.sha256).hexdigest()


def _role_url(role, password):
    parts = urllib.parse.urlsplit(os.environ["DATABASE_URL"])
    netloc = "{}:{}@{}:{}".format(
        urllib.parse.quote(role, safe=""),
        urllib.parse.quote(password, safe=""),
        parts.hostname,
        parts.port or 5432,
    )
    return urllib.parse.urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def api_url():
    return _role_url(API_ROLE, API_PASSWORD)


def worker_url():
    return _role_url(WORKER_ROLE, WORKER_PASSWORD)


@contextmanager
def admin_conn(autocommit=True):
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=autocommit) as conn:
        yield conn


@contextmanager
def admin_cursor(autocommit=True):
    with admin_conn(autocommit=autocommit) as conn, conn.cursor() as cur:
        yield cur


def provision_org(cur, org_id, site_ids=()):
    """Idempotently seed org, optional sites, and an active signing key."""
    org_id = str(org_id)
    token = org_id[:8]
    cur.execute(
        "INSERT INTO organizations (id, name, slug) VALUES (%s,%s,%s) ON CONFLICT (id) DO NOTHING",
        (org_id, f"Org {token}", f"org-{token}"),
    )
    for site_id in site_ids:
        site_id = str(site_id)
        cur.execute(
            "INSERT INTO sites (id, org_id, name, slug) VALUES (%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
            (site_id, org_id, f"Site {site_id[:8]}", f"site-{site_id[:8]}"),
        )
    key_id = key_id_for(org_id)
    cur.execute(
        "INSERT INTO app_crypto.signing_keys (key_id, org_id, secret) VALUES (%s,%s,%s) "
        "ON CONFLICT (key_id) DO UPDATE SET secret = EXCLUDED.secret, status = 'active', "
        "valid_from = now(), valid_until = NULL, revoked_at = NULL",
        (key_id, org_id, TEST_KEY),
    )
    return key_id


@contextmanager
def raw_cursor(role):
    """Role connection with no tenant context (autocommit; read-only probes)."""
    url = api_url() if role == API_ROLE else worker_url()
    with psycopg.connect(url, autocommit=True) as conn, conn.cursor() as cur:
        yield cur


@contextmanager
def tenant_cursor(role, org_id, site_id=None, window=None, key_id=None, signature=None):
    """Role connection with a validated tenant context for one transaction.

    Signs with TEST_KEY unless an explicit key/signature is supplied (used by
    negative tests). Rolls back on exit so tests leave no residue.
    """
    url = api_url() if role == API_ROLE else worker_url()
    org_id = str(org_id)
    site_id = str(site_id) if site_id else None
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_backend_pid()")
            pid = cur.fetchone()[0]
            window = current_window() if window is None else window
            key_id = key_id or key_id_for(org_id)
            sig = sign(key_id, org_id, site_id, window, pid) if signature is None else signature
            cur.execute(
                "SELECT app_tenant.set_tenant(%s,%s,%s,%s,%s)",
                (key_id, org_id, site_id, window, sig),
            )
            if cur.fetchone()[0] is not True:
                raise RuntimeError(
                    f"harness: set_tenant refused for role={role} org={org_id} site={site_id}"
                )
            yield cur
        conn.rollback()


def assert_context_cleared(cur):
    cur.execute(
        "SELECT count(*) FROM unnest(%s::text[]) AS k(name) "
        "WHERE nullif(current_setting(k.name, true), '') IS NOT NULL",
        (list(GUC_KEYS),),
    )
    assert cur.fetchone()[0] == 0, "tenant context GUCs not cleared"


def context_values(cur):
    cur.execute(
        "SELECT k.name, nullif(current_setting(k.name, true), '') "
        "FROM unnest(%s::text[]) AS k(name)",
        (list(GUC_KEYS),),
    )
    return dict(cur.fetchall())


def q_one(cur, query, params=None):
    cur.execute(query, params)
    return cur.fetchone()
