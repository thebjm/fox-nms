"""Typed, fail-closed authorization contract for NMS multi-tenant architecture.

This module provides typed data structures and validation rules for
tenant membership and authorization context. It is intentionally
prototype-only: no database, no production identity lifecycle, no
token revocation.  Downstream FastAPI dependencies should implement
the MembershipProvider protocol with a real persistence layer.

All functions and types are pure Python — no FastAPI, no database
dependency, no secrets hard-coded.

# Provenance boundary (FIX8D)

A module-private provenance registry links each context produced by
validate_membership() to an immutable snapshot of its security-relevant
fields.  The registry is keyed by id(context) only as a fast index; a
lookup is accepted solely when a weak reference in the entry resolves
to the exact same object (``is``).  The weak reference carries a cleanup
callback that removes the entry when the context is garbage-collected.
This prevents recycled object ids, equal-valued objects, subclasses,
copies and forged contexts from inheriting provenance.  Access is
guarded by a re-entrant lock for thread safety.

check_permission() compares current field values against the stored
snapshot and denies if any field has mutated.  Direct construction,
copying, cloning, or reconstruction will never produce a registered
entry, so those contexts are always denied regardless of field values
or _trusted state.

The snapshot mechanism ensures that even a genuinely validated context
whose fields are later mutated is rejected — the registry stores the
exact values that existed at validation time, and any subsequent
mutation causes authorization to fail closed.

All functions and types are pure Python — no FastAPI, no database
dependency, no secrets hard-coded.
"""

from __future__ import annotations

import abc
import gc
import logging
import threading
from datetime import datetime, timezone
from enum import Enum
from typing import Protocol, TypedDict
import weakref

# -------------------------------------------------------------------------
# Logger for provider errors (safe, no secrets)
# -------------------------------------------------------------------------

logger = logging.getLogger("nms.auth")


# -------------------------------------------------------------------------
# 1. Stable user identity
# -------------------------------------------------------------------------

UserIdentity = str  # stable immutable user identifier (e.g. "user-001")


# -------------------------------------------------------------------------
# 2. Membership role and status enums
# -------------------------------------------------------------------------


class MembershipRole(str, Enum):
    """Role held by a user within a single tenant membership."""

    PLATFORM_ADMIN = "platform-admin"
    TENANT_ADMIN = "tenant-admin"
    TENANT_OPERATOR = "tenant-operator"
    READONLY = "readonly"


class MembershipStatus(str, Enum):
    """Status of a user-to-tenant membership."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    SUSPENDED = "suspended"


# -------------------------------------------------------------------------
# New: Account status enum (separate from membership status)
# -------------------------------------------------------------------------


class AccountStatus(str, Enum):
    """Status of a user account, independent of tenant membership."""

    ACTIVE = "active"
    DISABLED = "disabled"
    SUSPENDED = "suspended"


# -------------------------------------------------------------------------
# 2. Tenant membership data structure
# -------------------------------------------------------------------------


class TenantMembership(TypedDict):
    """One user-to-tenant membership entry.

    Each membership carries its own role and status.  A user may have
    multiple memberships, each for a different tenant.
    """

    user_id: UserIdentity
    tenant_id: str
    role: MembershipRole
    status: MembershipStatus


# -------------------------------------------------------------------------
# 3. Active-tenant selection
# -------------------------------------------------------------------------


class ActiveTenantSelection(TypedDict):
    """Explicit active-tenant selection for a request.

    The requester must produce a newly-validated authorization context
    matching this selection.
    """

    user_id: UserIdentity
    tenant_id: str


# -------------------------------------------------------------------------
# 4. MembershipProvider protocol (trusted validation boundary)
# -------------------------------------------------------------------------


class MembershipProvider(Protocol):
    """Trusted interface for retrieving and validating membership data.

    This is a protocol (structural interface).  Concrete production
    implementations must query a database or other persistent store.
    This stage defines only the interface; no implementation is provided.

    Callers must not treat JWT claims or request parameters as a trusted
    membership source.  Only objects satisfying this protocol (or a
    compatible subclass) may be used to construct a
    ValidatedAuthorizationContext.
    """

    def get_membership(
        self, user_id: UserIdentity, tenant_id: str
    ) -> TenantMembership | None:
        """Return the membership for *user_id* in *tenant_id*, or ``None``.

        The implementation must enforce that the returned membership's
        ``user_id`` matches the supplied *user_id* and that the
        membership is in a state that authorises access.
        """
        ...


# -------------------------------------------------------------------------
# 5. Account status provider protocol (trusted validation boundary)
# -------------------------------------------------------------------------


class AccountStatusProvider(Protocol):
    """Trusted interface for retrieving and validating account status.

    This is a protocol (structural interface).  Concrete production
    implementations must query a data source for account status.
    This stage defines only the interface; no implementation is provided.

    Callers must not treat JWT claims, request headers, or caller-supplied
    booleans as proof of account status.

    The provider must receive a stable user identity and retrieve
    authoritative account status information.
    """

    def get_account_status(self, user_id: UserIdentity) -> AccountStatus | None:
        """Return the account status for *user_id*, or ``None`` if
        the account status is unknown or the provider cannot be reached.
        """
        ...


# -------------------------------------------------------------------------
# Module-private weak-reference provenance registry (FIX8D)
# -------------------------------------------------------------------------

#: Provenance snapshot captured at validation time.
_ProvenanceSnapshot = tuple[
    str, str, MembershipRole, AccountStatus, MembershipStatus, bool
]

#: A registry entry.  It is weak-referenceable so it can carry a weakref
#: callback to the *context* object (the value, not the snapshot).  The
#: snapshot is held strongly here, but no strong reference to the context
#: is retained, so entries cannot keep contexts alive.
class _ProvenanceRecord:
    __slots__ = ("context_ref", "snapshot")

    def __init__(
        self,
        context_ref: weakref.ReferenceType[ValidatedAuthorizationContext],
        snapshot: _ProvenanceSnapshot,
    ) -> None:
        self.context_ref = context_ref
        self.snapshot = snapshot


#: Module-private provenance registry keyed by id(context).
#:
#: Security properties:
#:   * id() is used only as a fast lookup index, never as proof of identity.
#:     A lookup is accepted only when ``record.context_ref() is context``;
#:     a stale entry whose id was recycled therefore cannot authorize a
#:     different object.
#:   * Each record holds a weakref to the context with a callback that
#:     removes the entry when the context is garbage-collected, so stale
#:     entries do not accumulate and no strong reference is retained.
#:   * A re-entrant lock guards registration, lookup and cleanup because
#:     weakref callbacks may run on any thread during garbage collection.
#:   * The class's value-based __eq__/__hash__ are deliberately not used
#:     for provenance; identity is always verified with ``is``.
__validated_context_registry: dict[int, _ProvenanceRecord] = {}
__registry_lock = threading.RLock()


def _register_context(
    context: ValidatedAuthorizationContext,
    snapshot: _ProvenanceSnapshot,
) -> None:
    """Register a freshly validated context. Called only by validate_membership()."""
    context_id = id(context)

    def _on_collected(
        ref: weakref.ReferenceType[ValidatedAuthorizationContext],
        key: int = context_id,
    ) -> None:
        with __registry_lock:
            current = __validated_context_registry.get(key)
            if current is not None and current.context_ref is ref:
                del __validated_context_registry[key]

    record = _ProvenanceRecord(weakref.ref(context, _on_collected), snapshot)
    with __registry_lock:
        __validated_context_registry[context_id] = record


def _lookup_snapshot(
    context: ValidatedAuthorizationContext,
) -> _ProvenanceSnapshot | None:
    """Return the provenance snapshot only for the exact registered object.

    Returns None for unregistered, forged, subclassed or recycled-id objects.
    """
    context_id = id(context)
    with __registry_lock:
        record = __validated_context_registry.get(context_id)
        if record is None:
            return None
        # Identity guard: a recycled id or an equal-but-different object
        # must never inherit another object's provenance.
        if record.context_ref() is not context:
            return None
        return record.snapshot


def _provenance_registry_size() -> int:
    """Return the current entry count. Introspection for regression tests."""
    with __registry_lock:
        return len(__validated_context_registry)


# -------------------------------------------------------------------------
# 5. Validated authorization context
# -------------------------------------------------------------------------


class ValidatedAuthorizationContext:
    """Immutable authorization context produced after validation through
    the MembershipProvider and AccountStatusProvider boundaries.

    Only code that has successfully passed through the trusted
    validation boundary may construct this context.  Callers must not
    fabricate or inject fields from request parameters, JWT claims, or
    uncontrolled booleans.

    This class is not a TypedDict.  Instances are distinguished from
    dictionaries at runtime by their type, and the provenance registry
    ensures that only contexts produced by :func:`validate_membership`
    are accepted by :func:`check_permission`.

    .. attribute:: user_id
        Authenticated user identifier.

    .. attribute:: active_tenant_id
        Tenant that has been verified for this request.

    .. attribute:: membership_verified
        ``True`` iff a valid membership was found and validated.

    .. attribute:: effective_role
        The membership's role for the active tenant.

    .. attribute:: account_status
        The user's account status: ``ACTIVE``, ``DISABLED``, or ``SUSPENDED``.
        ``ACTIVE`` is required for authorization to proceed.

    .. attribute:: membership_status
        The membership's status: ``ACTIVE``, ``INACTIVE``, or ``SUSPENDED``.
    """

    def __init__(
        self,
        user_id: UserIdentity,
        active_tenant_id: str,
        membership_verified: bool,
        effective_role: MembershipRole,
        account_status: AccountStatus,
        membership_status: MembershipStatus,
    ):
        self.user_id = user_id
        self.active_tenant_id = active_tenant_id
        self.membership_verified = membership_verified
        self.effective_role = effective_role
        self.account_status = account_status
        self.membership_status = membership_status
        self._trusted = False
        object.__setattr__(self, "_initialized", True)

    def __getitem__(self, name: str) -> object:
        return getattr(self, name, None)

    def __setattr__(self, name: str, value: object) -> None:
        if getattr(self, "_initialized", False):
            raise AttributeError(
                "ValidatedAuthorizationContext is immutable after construction"
            )
        super().__setattr__(name, value)

    def __repr__(self) -> str:
        return (
            f"ValidatedAuthorizationContext("
            f"user_id={self.user_id!r}, "
            f"active_tenant_id={self.active_tenant_id!r}, "
            f"membership_verified={self.membership_verified!r}, "
            f"effective_role={self.effective_role!r}, "
            f"account_status={self.account_status!r}, "
            f"membership_status={self.membership_status!r}"
            f")"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ValidatedAuthorizationContext):
            return NotImplemented
        return (
            self.user_id == other.user_id
            and self.active_tenant_id == other.active_tenant_id
            and self.membership_verified == other.membership_verified
            and self.effective_role == other.effective_role
            and self.account_status == other.account_status
            and self.membership_status == other.membership_status
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.user_id,
                self.active_tenant_id,
                self.membership_verified,
                self.effective_role,
                self.account_status,
                self.membership_status,
            )
        )


# -------------------------------------------------------------------------
# 6. Validation helpers (pure Python, no DB)
# -------------------------------------------------------------------------


def validate_membership(
    membership_provider: MembershipProvider | None,
    account_status_provider: AccountStatusProvider | None,
    user_id: UserIdentity,
    tenant_id: str,
) -> ValidatedAuthorizationContext | None:
    """Validate membership through the *membership_provider* and account
    status through the *account_status_provider*, and return a
    :class:`~ValidatedAuthorizationContext` if successful.

    If either provider returns ``None``, or if the membership or account
    is not in a state that authorises access, ``None`` is returned —
    authorization fails closed.

    The function enforces the following security rules:

    - *User mismatch*: the membership's ``user_id`` must match the
      supplied *user_id*.
    - *Tenant mismatch*: the membership's ``tenant_id`` must match the
      supplied *tenant_id*.
    - *Inactive/suspended membership*: memberships with ``status ==
      MembershipStatus.INACTIVE`` or
      ``MembershipStatus.SUSPENDED`` are rejected.
    - *Disabled/suspended account*: account status of ``DISABLED`` or
      ``SUSPENDED`` causes authorization to fail closed, regardless
      of membership status.
    - *Platform-admin bypass*: even if the membership role is
      ``MembershipRole.PLATFORM_ADMIN``, the function still requires a
      valid membership entry and an ``ACTIVE`` account status;:
      ``platform-admin`` alone does not substitute for tenant membership
      and active account status.
    - *Missing identifiers*: if *user_id* or *tenant_id* is empty or
      ``None``, ``None`` is returned.
    - *None provider*: a ``None`` provider yields ``None`` immediately.
    """

    if membership_provider is None:
        return None
    if not user_id or not user_id.strip():
        return None
    if not tenant_id or not tenant_id.strip():
        return None

    try:
        membership = membership_provider.get_membership(user_id, tenant_id)
    except Exception:
        logger.warning(
            "Membership provider error for user=%s tenant=%s",
            user_id, tenant_id,
            extra={"extra_safe": True},
        )
        return None
    if membership is None:
        return None

    try:
        _memb_user_id = membership["user_id"]
        _memb_tenant_id = membership["tenant_id"]
        _memb_role = membership["role"]
        _memb_status = membership["status"]
    except (KeyError, TypeError):
        return None

    if _memb_user_id != user_id:
        return None
    if _memb_tenant_id != tenant_id:
        return None
    if _memb_status in (MembershipStatus.INACTIVE, MembershipStatus.SUSPENDED):
        return None

    if account_status_provider is None:
        return None
    if not user_id or not user_id.strip():
        return None

    try:
        account_status = account_status_provider.get_account_status(user_id)
    except Exception:
        logger.warning(
            "Account status provider error for user=%s",
            user_id,
            extra={"extra_safe": True},
        )
        return None
    if account_status is None:
        return None
    if account_status in (AccountStatus.DISABLED, AccountStatus.SUSPENDED):
        return None

    ctx = ValidatedAuthorizationContext(
        user_id=user_id,
        active_tenant_id=_memb_tenant_id,
        membership_verified=True,
        effective_role=MembershipRole(_memb_role),
        account_status=account_status,
        membership_status=MembershipStatus(_memb_status),
    )
    # Store an immutable snapshot with a weak reference to the context so
    # provenance is tied to object identity, not a reusable id or field values.
    snapshot: _ProvenanceSnapshot = (
        user_id,
        _memb_tenant_id,
        MembershipRole(_memb_role),
        account_status,
        MembershipStatus(_memb_status),
        True,
    )
    _register_context(ctx, snapshot)
    object.__setattr__(ctx, "_trusted", True)
    return ctx


# -------------------------------------------------------------------------
# 7. Convenience: role/status checks on a context
# -------------------------------------------------------------------------


def is_effective_role(context: ValidatedAuthorizationContext, role: MembershipRole) -> bool:
    return context.effective_role == role


def is_membership_active(context: ValidatedAuthorizationContext) -> bool:
    return context.membership_status == MembershipStatus.ACTIVE


def is_account_active(context: ValidatedAuthorizationContext) -> bool:
    return context.account_status == AccountStatus.ACTIVE


def supports_tenant(
    context: ValidatedAuthorizationContext,
    tenant_id: str,
) -> bool:
    return context.active_tenant_id == tenant_id


# -------------------------------------------------------------------------
# 8. Authorization decision enum
# -------------------------------------------------------------------------


class AuthorizationDecision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"


# -------------------------------------------------------------------------
# 9. User permission enum
# -------------------------------------------------------------------------


class UserPermission(str, Enum):
    TENANT_ADMIN_READ_RESOURCES = "tenant-admin:read-resources"
    TENANT_ADMIN_MODIFY_RESOURCES = "tenant-admin:modify-resources"
    TENANT_ADMIN_MANAGE_TENANT = "tenant-admin:manage-tenant"
    TENANT_ADMIN_READ_AUDIT_LOGS = "tenant-admin:read-audit-logs"
    TENANT_OPERATOR_READ_RESOURCES = "tenant-operator:read-resources"
    READONLY_READ_RESOURCES = "readonly:read-resources"
    PLATFORM_ADMIN_PLATFORM_ONLY = "platform-admin:platform-only"


# -------------------------------------------------------------------------
# 10. Public: permission decision function
# -------------------------------------------------------------------------


def check_permission(
    context: object,
    permission: str,
) -> AuthorizationDecision:
    if context is None:
        return AuthorizationDecision.DENY
    if isinstance(context, dict):
        return AuthorizationDecision.DENY
    if not isinstance(context, ValidatedAuthorizationContext):
        return AuthorizationDecision.DENY
    # PROVENANCE CHECK (FIX8D): the exact context object must be registered.
    # id() is only a lookup index; _lookup_snapshot() additionally verifies
    # ``record.context_ref() is context`` so recycled ids, equal-valued
    # objects, subclasses and forged copies cannot inherit provenance.
    stored_snapshot = _lookup_snapshot(context)
    if stored_snapshot is None:
        return AuthorizationDecision.DENY
    # Snapshot verification: compare current field values against the
    # stored snapshot from validate_membership().  Any mutation causes
    # DENY, regardless of _trusted or other mutable attributes.
    (
        _stored_user_id,
        _stored_active_tenant_id,
        _stored_effective_role,
        _stored_account_status,
        _stored_membership_status,
        _stored_membership_verified,
    ) = stored_snapshot
    if context.user_id != _stored_user_id:
        return AuthorizationDecision.DENY
    if context.active_tenant_id != _stored_active_tenant_id:
        return AuthorizationDecision.DENY
    if context.effective_role != _stored_effective_role:
        return AuthorizationDecision.DENY
    if context.account_status != _stored_account_status:
        return AuthorizationDecision.DENY
    if context.membership_status != _stored_membership_status:
        return AuthorizationDecision.DENY
    if context.membership_verified != _stored_membership_verified:
        return AuthorizationDecision.DENY
    # Defense-in-depth: _trusted is still checked but the primary
    # provenance mechanism is the registry + snapshot verification.
    if not getattr(context, "_trusted", False):
        return AuthorizationDecision.DENY
    try:
        _user_id = context.user_id
        _active_tenant_id = context.active_tenant_id
        _membership_verified = context.membership_verified
        _effective_role = context.effective_role
        _account_status = context.account_status
        _membership_status = context.membership_status
    except AttributeError:
        return AuthorizationDecision.DENY
    if not _user_id or not str(_user_id).strip():
        return AuthorizationDecision.DENY
    if not _active_tenant_id or not str(_active_tenant_id).strip():
        return AuthorizationDecision.DENY
    if _account_status != AccountStatus.ACTIVE:
        return AuthorizationDecision.DENY
    if _membership_status != MembershipStatus.ACTIVE:
        return AuthorizationDecision.DENY
    if _membership_verified is not True:
        return AuthorizationDecision.DENY
    if (
        _effective_role == MembershipRole.PLATFORM_ADMIN
        and permission != UserPermission.PLATFORM_ADMIN_PLATFORM_ONLY
    ):
        return AuthorizationDecision.DENY
    try:
        _valid_perm = UserPermission(permission)
    except ValueError:
        return AuthorizationDecision.DENY
    role = _effective_role
    if role == MembershipRole.TENANT_ADMIN:
        if _valid_perm == UserPermission.TENANT_ADMIN_READ_RESOURCES:
            return AuthorizationDecision.ALLOW
        if _valid_perm == UserPermission.TENANT_ADMIN_MODIFY_RESOURCES:
            return AuthorizationDecision.ALLOW
        if _valid_perm == UserPermission.TENANT_ADMIN_MANAGE_TENANT:
            return AuthorizationDecision.ALLOW
        if _valid_perm == UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS:
            return AuthorizationDecision.ALLOW
        return AuthorizationDecision.DENY
    if role == MembershipRole.TENANT_OPERATOR:
        if _valid_perm == UserPermission.TENANT_OPERATOR_READ_RESOURCES:
            return AuthorizationDecision.ALLOW
        return AuthorizationDecision.DENY
    if role == MembershipRole.READONLY:
        if _valid_perm == UserPermission.READONLY_READ_RESOURCES:
            return AuthorizationDecision.ALLOW
        return AuthorizationDecision.DENY
    if role == MembershipRole.PLATFORM_ADMIN:
        if _valid_perm == UserPermission.PLATFORM_ADMIN_PLATFORM_ONLY:
            return AuthorizationDecision.ALLOW
        return AuthorizationDecision.DENY
    return AuthorizationDecision.DENY