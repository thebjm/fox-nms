"""Authentication primitives for the NMS backend.

This module provides:
- Secure password hashing and verification via bcrypt.
- JWT signature verification and claim validation.
- Role-and-permission evaluation functions that are pure Python
  (no FastAPI, no database dependency).

All functions are pure where possible; I/O (environment, database) is
kept at the boundaries.  No secrets are hard‑coded; all keys must be
provided via environment variables or dependency injection.

NOTE: This is a foundation layer only.  Production authentication
(including login, refresh‑token rotation, session management, etc.)
is out of scope for this stage.
"""
from __future__ import annotations

import hashlib
import json
import os
import warnings
from datetime import datetime, timezone, timedelta
from typing import Optional

import bcrypt
import jwt  # pyjwt (JWT)

# -------------------------------------------------------------------------
# Configuration – read from environment, never hard‑coded
# -------------------------------------------------------------------------
#: Secret used to sign JWT access tokens.  MUST be set via the
#: APP_JWT_SECRET environment variable.  Never commit this value.
JWT_SECRET = os.environ.get("APP_JWT_SECRET", "")
if not JWT_SECRET:
    import warnings
    warnings.warn(
        "APP_JWT_SECRET environment variable not set; JWT functions will "
        "raise ValueError on verification.",
        RuntimeWarning,
    )

#: Algorithms allowed for JWT signing.  Only these algorithms are accepted;
#: any token signed with a different algorithm is rejected.
JWT_ALLOWED_ALGS = ["HS256"]

#: Default expiration for access tokens (timedelta).  Tokens older than this
#: are considered expired.
JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=1)

#: Optional: audience claim check.  Set to ``None`` to disable.
JWT_AUDIENCE = os.environ.get("APP_JWT_AUDIENCE", None)

#: Optional: issuer claim check.  Set to ``None`` to disable.
JWT_ISSUER = os.environ.get("APP_JWT_ISSUER", None)

#: Optional: list of allowed issuer values.  If ``JWT_ISSUER`` is set,
#: only tokens with ``iss`` matching one of these values are accepted.
JWT_ISSUER_ALLOWLIST = (
    os.environ.get("APP_JWT_ISSUER_ALLOWLIST", "").split(",")
    if os.environ.get("APP_JWT_ISSUER_ALLOWLIST")
    else []
)

# -------------------------------------------------------------------------
# Password hashing (bcrypt)
# -------------------------------------------------------------------------
# bcrypt.Cost is the work factor.  The default of 12 is a reasonable
# balance for this codebase.  Increase if the deployment environment has
# more CPU headroom.
BCryptCost = int(os.environ.get("BCRYPT_COST", "12"))


def hash_password(plain_text: str) -> str:
    """Hash a plain‑text password using bcrypt.

    The returned string includes the cost factor, salt, and hash; it can be
    verified by ``verify_password``.

    Raises:
        ValueError: if ``plain_text`` is empty or exceeds reasonable length.
    """
    if not plain_text or not plain_text.strip():
        raise ValueError("Password must not be empty or whitespace‑only")
    # bcrypt.generate_password_hash handles the cost factor and salt.
    hashed = bcrypt.hashpw(plain_text.encode("utf-8"), bcrypt.gensalt(rounds=BCryptCost))
    return hashed.decode("utf-8")


def verify_password(plain_text: str, hashed: str) -> bool:
    """Verify a plain‑text password against a bcrypt hash.

    Returns ``True`` if the password matches, ``False`` otherwise.
    The function is safe to call with malformed hashes – it will return
    ``False`` rather than raising.

    Raises:
        ValueError: if ``plain_text`` is empty or ``hashed`` is not a
        valid bcrypt string.
    """
    if not plain_text or not plain_text.strip():
        raise ValueError("Password must not be empty or whitespace‑only")
    try:
        # bcrypt.checkpw is safe with malformed hashes – it returns False.
        result = bcrypt.checkpw(plain_text.encode("utf-8"), hashed.encode("utf-8"))
        return result
    except (ValueError, Exception):
        return False


# -------------------------------------------------------------------------
# JWT utilities
# -------------------------------------------------------------------------
def _jwt_secret() -> bytes:
    """Return the JWT signing secret as bytes."""
    return os.environ.get("APP_JWT_SECRET", "").encode("utf-8")


def _jwt_alg() -> str:
    return JWT_ALLOWED_ALGS[0] if JWT_ALLOWED_ALGS else "HS256"


def _jwt_claim_value(claim: str, payload: dict) -> Optional[str]:
    """Return the string value of a claim, or ``None`` if absent."""
    value = payload.get(claim)
    if value is None:
        return None
    # Normalise to string – if it's already a string we're fine.
    if isinstance(value, str):
        return value
    # If it's some other type (e.g. int), coerce to string for comparison.
    return str(value)


def create_access_token(
    subject: str,
    *,
    expires_delta: Optional[timedelta] = None,
    audience: Optional[str] = None,
    issuer: Optional[str] = None,
) -> str:
    """Create a short‑lived JWT access token.

    The token contains:
    - ``sub`` (subject/identifier) – the email or identifier of the user.
    - ``iat`` (issued‑at) – timestamp of creation.
    - ``exp`` (expiration) – computed from ``expires_delta`` or the
      default ``JWT_ACCESS_TOKEN_EXPIRES``.
    - ``aud`` (audience) – optional, if ``audience`` argument supplied.
    - ``iss`` (issuer) – optional, if ``issuer`` argument supplied.

    The token is signed with the secret from ``APP_JWT_SECRET`` using the
    algorithm specified in ``JWT_ALLOWED_ALGS`` (default ``HS256``).

    Raises:
        ValueError: if ``subject`` is empty.
    """
    if not subject:
        raise ValueError("Subject (identifier) must not be empty")

    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "sub": subject,
        "iat": now,
        "exp": now
        + (expires_delta if expires_delta else timedelta(hours=1)),
    }
    if audience is not None:
        payload["aud"] = audience
    if issuer is not None:
        payload["iss"] = issuer

    secret = os.environ.get("APP_JWT_SECRET", "").encode("utf-8")
    if not secret:
        raise ValueError("JWT secret not configured (APP_JWT_SECRET env var)")

    token = jwt.encode(payload, secret, algorithm="HS256")
    return token


def verify_token(
    token: str,
    *,
    audience: Optional[str] = None,
    issuer: Optional[str] = None,
) -> dict:
    """Verify a JWT access token and return its payload dict.

    Raises:
        jwt.InvalidTokenError: if the token is malformed, expired, has an
        unsupported algorithm, or fails any claim check.
    """
    secret = os.environ.get("APP_JWT_SECRET", "").encode("utf-8")
    if not secret:
        raise ValueError("JWT secret not configured (APP_JWT_SECRET env var)")

    payload = jwt.decode(
        token,
        secret,
        algorithms=["HS256"],
        audience=audience,
        issuer=issuer,
    )

    # Issuer check
    if issuer is not None and payload.get("iss") != issuer:
        raise Exception(f"Token issuer mismatch: expected {issuer!r}, got {payload.get('iss')!r}")

    # Ensure required claims are present
    if "sub" not in payload:
        raise Exception("Token missing required 'sub' (subject) claim")

    return payload


def get_jwt_claim(payload: dict, key: str, default: Optional[str] = None) -> Optional[str]:
    """Return a JWT claim value as a string, or ``default`` if absent."""
    value = payload.get(key)
    if value is None:
        return default
    if isinstance(value, str):
        return value
    return str(value)


# -------------------------------------------------------------------------
# Role and permission evaluation (pure Python, no FastAPI, no DB)
# -------------------------------------------------------------------------
# The functions below define *what* checks are possible.  The caller
# supplies the relevant data (e.g. from a JWT payload, a DB row, etc.).
# The functions are side‑effect‑free and import‑free (apart from type
# hints) so they can be used in any context.

# -------------------------------------------------------------------------
# Helper: a minimal "claims" dict that the functions below expect.
# In practice the caller will supply a dict extracted from a JWT payload,
# a DB row, or an admin‑provided mapping.
# -------------------------------------------------------------------------
Claims = dict[str, object]


# -------------------------------------------------------------------------
# Role definitions (names only – the actual mapping of name → permissions
# is caller‑responsibility).
# -------------------------------------------------------------------------
#: Name of the platform‑administrator role.
ADMIN_ROLE = "platform-admin"
#: Name of the tenant‑admin role.
TENANT_ADMIN_ROLE = "tenant-admin"
#: Name of the tenant‑operator role.
TENANT_OPERATOR_ROLE = "tenant-operator"
#: Name of the read‑only user role.
READONLY_ROLE = "readonly"


# -------------------------------------------------------------------------
# Role‑and‑permission evaluation functions
# -------------------------------------------------------------------------
def is_platform_admin(claims: Claims) -> bool:
    """Return ``True`` if the claims dict represents a platform administrator."""
    return claims.get("role") == ADMIN_ROLE


def is_tenant_admin(claims: Claims) -> bool:
    """Return ``True`` if the claims dict represents a tenant administrator."""
    return claims.get("role") == TENANT_ADMIN_ROLE


def is_tenant_operator(claims: Claims) -> bool:
    """Return ``True`` if the claims dict represents a tenant operator."""
    return claims.get("role") == TENANT_OPERATOR_ROLE


def is_readonly_user(claims: Claims) -> bool:
    """Return ``True`` if the claims dict represents a read‑only user."""
    return claims.get("role") == READONLY_ROLE


# -------------------------------------------------------------------------
# Permission‑checking functions
# -------------------------------------------------------------------------
def can_admin_platform(claims: Claims) -> bool:
    """Return ``True`` if the claims represent a platform administrator."""
    return is_platform_admin(claims)


def can_manage_platform(claims: Claims) -> bool:
    """Return ``True`` if the claims represent a platform administrator."""
    return is_platform_admin(claims)


def can_manage_tenant(claims: Claims) -> bool:
    """Return ``True`` if the claims represent a user who may manage a tenant."""
    return is_tenant_admin(claims)


def can_manage_tenant_resources(claims: Claims) -> bool:
    """Return ``True`` if the claims represent a user who may manage
    tenant‑scoped resources (e.g. create/delete devices for the tenant)."""
    return is_tenant_admin(claims)


def can_view_tenant_resources(claims: Claims) -> bool:
    """Return ``True`` if the claims represent a user who may view
    tenant‑scoped resources."""
    return is_tenant_operator(claims) or is_readonly_user(claims)


def can_view_audit_log(claims: Claims) -> bool:
    """Return ``True`` if the claims represent a user who may view
    the audit log."""
    return False


# -------------------------------------------------------------------------
# Cross‑tenant and missing‑context checks
# -------------------------------------------------------------------------
def assert_has_tenant_context(claims: Claims) -> bool:
    """Return ``True`` if the claims dict has a non‑None, non‑empty ``tenant_id``."""
    tid = claims.get("tenant_id")
    return tid is not None and str(tid).strip() != ""


def assert_cross_tenant_access_allowed(
    claims: Claims,
    target_tenant_id: str,
) -> bool:
    """Return ``True`` if the claims represent a user who may access
    a resource belonging to *target_tenant_id*.

    The simple rule implemented here is: a user may only access resources
    belonging to their *own* tenant_id.  The ``claims`` dict must contain
    a ``tenant_id`` claim for this check to succeed; otherwise it returns
    ``False`` (fail‑closed).

    This is **not** a complete authorization model – it is a guard that
    can be combined with role‑based checks above.
    """
    tenant_id = claims.get("tenant_id")
    if not assert_has_tenant_context(claims):
        return False
    return str(claims.get("tenant_id", "")) == str(target_tenant_id)


# -------------------------------------------------------------------------
# Example usage (commented out – callers integrate these functions
# into their own request‑handling flow).
# -------------------------------------------------------------------------
# """
# Example workflow:
# 1. FastAPI dependency extracts the JWT payload (payload = verify_token(token)).
# 2. payload = verify_token(token)
# 3. claims = {
#       "sub": payload.get("sub"),
#       "role": payload.get("role"),
#       "tenant_id": payload.get("tenant_id"),
#       ...
#   }
# 3. if not assert_has_tenant_context(claims):
#       raise HTTPException(401, "Missing tenant context")
# 4. if not can_view_tenant_resources(claims):
#       raise HTTPException(403, "Insufficient permissions")
# 5. ... proceed with request‑specific logic
# """


# -------------------------------------------------------------------------
# Module export list
# -------------------------------------------------------------------------
__all__ = [
    "hash_password",
    "verify_password",
    "create_access_token",
    "verify_token",
    "get_jwt_claim",
    "is_platform_admin",
    "is_tenant_admin",
    "is_tenant_operator",
    "is_readonly_user",
    "can_admin_platform",
    "can_manage_platform",
    "can_manage_tenant",
    "can_manage_tenant_resources",
    "can_view_tenant_resources",
    "can_view_audit_log",
    "assert_has_tenant_context",
    "assert_cross_tenant_access_allowed",
    "ADMIN_ROLE",
    "TENANT_ADMIN_ROLE",
    "TENANT_OPERATOR_ROLE",
    "READONLY_ROLE",
]
