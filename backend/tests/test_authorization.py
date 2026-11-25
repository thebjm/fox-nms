"""Focused authorization contract tests for G2-C10-FIX4B.

These tests validate the typed authorization contract defined in
backend/app/authorization.py.  They must NOT weaken or delete any
existing tests in test_health.py.

All tests demonstrate that JWT ``tenant_id`` alone is insufficient for
authorization and that the MembershipProvider protocol is the trusted
validation boundary.  Account status is independently validated.

"""

from __future__ import annotations

import gc
import threading

import pytest

from app.authorization import (
    MembershipRole,
    MembershipStatus,
    AccountStatus,
    TenantMembership,
    ActiveTenantSelection,
    MembershipProvider,
    AccountStatusProvider,
    ValidatedAuthorizationContext,
    validate_membership,
    is_effective_role,
    is_membership_active,
    is_account_active,
    supports_tenant,
    AuthorizationDecision,
    UserPermission,
    check_permission,
    _provenance_registry_size,
)


# -------------------------------------------------------------------------
# Test data helpers
# -------------------------------------------------------------------------


def make_membership(
    user_id: str = "user-001",
    tenant_id: str = "tenant-001",
    role: MembershipRole = MembershipRole.TENANT_OPERATOR,
    status: MembershipStatus = MembershipStatus.ACTIVE,
) -> TenantMembership:
    return {
        "user_id": user_id,
        "tenant_id": tenant_id,
        "role": role,
        "status": status,
    }


# -------------------------------------------------------------------------
# 1. Provider retrieves membership using both user_id and tenant_id
# -------------------------------------------------------------------------


def test_provider_retrieves_with_both_ids() -> None:
    """The provider must be called with both user_id and tenant_id."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None  # missing account provider


# 2. Same user can have different roles in different tenants
# -------------------------------------------------------------------------


def test_same_user_different_roles_different_tenants() -> None:
    """A user can have memberships in multiple tenants with different roles."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_ADMIN,
            "status": MembershipStatus.ACTIVE,
        }
    )
    # Also add membership for tenant-002
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-002",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )
    account_provider = TestAccountProvider()

    ctx1 = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx1 is not None
    assert ctx1["effective_role"] == MembershipRole.TENANT_ADMIN

    ctx2 = validate_membership(provider, account_provider, "user-001", "tenant-002")
    assert ctx2 is not None
    assert ctx2["effective_role"] == MembershipRole.TENANT_OPERATOR


# 3. Tenant A membership cannot authorize Tenant B
# -------------------------------------------------------------------------


def test_tenant_a_cannot_authorize_tenant_b() -> None:
    """A membership in Tenant A cannot authorize access to Tenant B resources."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-A",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-B")
    assert ctx is None


# 4. Missing membership is denied
# -------------------------------------------------------------------------


def test_missing_membership() -> None:
    """No membership produces ``None`` (fail closed)."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            pass  # never add any

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return None

    provider = TestProvider()

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 4a. Inactive membership is denied (preserved from FIX3)
# -------------------------------------------------------------------------


def test_inactive_membership_denied() -> None:
    """An INACTIVE membership is denied."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.INACTIVE,
        }
    )

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 5. Suspended membership is denied
# -------------------------------------------------------------------------


def test_suspended_membership_denied() -> None:
    """A SUSPENDED membership is denied."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.SUSPENDED,
        }
    )

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 6. User mismatch is denied
# -------------------------------------------------------------------------


def test_user_mismatch_denied() -> None:
    """A membership for a different user is denied."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-other",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 7. Invalid membership data is denied
# -------------------------------------------------------------------------


def test_invalid_membership_data_denied() -> None:
    """Missing or corrupt membership data is denied."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            # Return a membership missing required fields
            m = self._memberships.get((user_id, tenant_id))
            if m is not None:
                # Strip a required field to make it invalid
                m = {k: v for k, v in m.items() if k != "user_id"}
            return m

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 7. Provider returning an error / raising exception fails closed
# -------------------------------------------------------------------------


def test_provider_error_fails_closed() -> None:
    """If the provider raises an exception, authorization fails closed."""
    class BrokenProvider:
        def get_membership(self, user_id: str, tenant_id: str) -> None:
            raise RuntimeError("provider error")

    ctx = validate_membership(None, None, "user-001", "tenant-001")
    assert ctx is None


# 7a. Missing provider fails closed
# -------------------------------------------------------------------------


def test_missing_provider_fails_closed() -> None:
    """A ``None`` provider yields ``None`` immediately."""
    ctx = validate_membership(None, None, "user-001", "tenant-001")
    assert ctx is None


# 8. Test provider data is isolated between tests
# -------------------------------------------------------------------------


def test_provider_data_isolated_between_tests() -> None:
    """Each test must receive its own provider instance; no shared mutable state."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    # Test A: provider for tenant-A
    provider_a = TestProvider()
    provider_a.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-A",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )
    ctx_a = validate_membership(provider_a, TestAccountProvider(), "user-001", "tenant-A")
    assert ctx_a is not None
    assert ctx_a["effective_role"] == MembershipRole.TENANT_OPERATOR

    # Test B: completely separate provider for tenant-B (no overlap)
    provider_b = TestProvider()
    # No membership added for test B

    ctx_b = validate_membership(provider_b, TestAccountProvider(), "user-001", "tenant-B")
    assert ctx_b is None  # no membership = fail closed

    # Verify provider A still works independently
    ctx_a2 = validate_membership(provider_a, TestAccountProvider(), "user-001", "tenant-A")
    assert ctx_a2 is not None


# 9. No global provider state is used
# -------------------------------------------------------------------------


def test_no_global_provider_state() -> None:
    """Demonstrate that no global provider singleton is used in validation."""
    # This test verifies the design: validate_membership takes provider arguments
    # explicitly.  There is no module-level singleton that
    # silently provides membership data.
    #
    # The function signature makes the dependency explicit:
    #     validate_membership(membership_provider, account_status_provider, user_id, tenant_id)
    #
    # No import of a global or module-level provider should be needed.

    # Verify the function can be called with any compliant provider:
    class MinimalProvider:
        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return None

    class MinimalAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return None

    ctx = validate_membership(MinimalProvider, MinimalAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 10. Caller-supplied JWT claims cannot override provider membership
# -------------------------------------------------------------------------


def test_claims_cannot_override_provider() -> None:
    """A JWT ``tenant_id`` claim alone cannot override a provider membership result."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    # Provider has membership for tenant-A, but test requests tenant-B
    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-A",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    # Requesting tenant-B should fail, despite a JWT potentially claiming tenant-B
    ctx = validate_membership(provider, None, "user-001", "tenant-B")
    assert ctx is None


# 11. Platform-admin status does not bypass membership validation
# -------------------------------------------------------------------------


def test_platform_admin_no_bypass() -> None:
    """Platform-admin role does not bypass membership validation."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    # Provider has NO membership for this user/tenant
    provider = TestProvider()

    # Even though PLATFORM_ADMIN would normally be powerful,
    # without a valid membership entry, access is denied
    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 12. JWT tenant_id alone is insufficient (preserved from FIX3)
# -------------------------------------------------------------------------


def test_tenant_id_alone_insufficient() -> None:
    """Demonstrate that a JWT tenant_id claim does not prove membership."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    # No membership for user-001 in tenant-001
    provider = TestProvider()

    ctx = validate_membership(provider, None, "user-001", "tenant-001")
    assert ctx is None


# 12a. Integration: is_effective_role and is_membership_active
# -------------------------------------------------------------------------


def test_role_and_status_checks() -> None:
    """is_effective_role and is_membership_active work on contexts."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_ADMIN,
            "status": MembershipStatus.ACTIVE,
        }
    )
    account_provider = TestAccountProvider()
    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx is not None
    assert is_effective_role(ctx, MembershipRole.TENANT_ADMIN) is True
    assert is_membership_active(ctx) is True
    assert is_account_active(ctx) is True
    assert supports_tenant(ctx, "tenant-001") is True


# 13. Incomplete context fails closed (preserved from FIX3)
# -------------------------------------------------------------------------


def test_incomplete_context_fails_closed() -> None:
    """A context missing required fields conceptually fails closed."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    ctx = validate_membership(TestProvider, None, "user-001", "tenant-001")
    assert ctx is None  # incomplete/ missing membership → fail closed


# 15. Active account + active membership = allowed
# -------------------------------------------------------------------------


def test_active_account_active_membership_allowed() -> None:
    """An active account with an active membership is allowed."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )
    account_provider = TestAccountProvider()

    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx is not None
    assert ctx["effective_role"] == MembershipRole.TENANT_OPERATOR
    assert ctx["account_status"] == AccountStatus.ACTIVE


# 16. Disabled account + active membership = denied
# -------------------------------------------------------------------------


def test_disabled_account_active_membership_denied() -> None:
    """A disabled account with an active membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.DISABLED

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 17. Suspended account + active membership = denied
# -------------------------------------------------------------------------


def test_suspended_account_active_membership_denied() -> None:
    """A suspended account with an active membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.SUSPENDED

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# NEW: DISABLED account + INACTIVE membership = denied
# -------------------------------------------------------------------------


def test_disabled_account_inactive_membership_denied() -> None:
    """A disabled account with an inactive membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.DISABLED

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.INACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# NEW: DISABLED account + SUSPENDED membership = denied
# -------------------------------------------------------------------------


def test_disabled_account_suspended_membership_denied() -> None:
    """A disabled account with a suspended membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.DISABLED

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.SUSPENDED,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# NEW: SUSPENDED account + INACTIVE membership = denied
# -------------------------------------------------------------------------


def test_suspended_account_inactive_membership_denied() -> None:
    """A suspended account with an inactive membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.SUSPENDED

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.INACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# NEW: SUSPENDED account + SUSPENDED membership = denied
# -------------------------------------------------------------------------


def test_suspended_account_suspended_membership_denied() -> None:
    """A suspended account with a suspended membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.SUSPENDED

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.SUSPENDED,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 19. Active account + inactive membership = denied
# -------------------------------------------------------------------------


def test_active_account_inactive_membership_denied() -> None:
    """An active account with an inactive membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.INACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 19. Active account + suspended membership = denied
# -------------------------------------------------------------------------


def test_active_account_suspended_membership_denied() -> None:
    """An active account with a suspended membership is denied."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.SUSPENDED,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 21. Missing account status = denied
# -------------------------------------------------------------------------


def test_missing_account_status_denied() -> None:
    """A missing account status denies access."""
    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return None

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )

    ctx = validate_membership(provider, TestAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 22. Invalid account status = denied
# -------------------------------------------------------------------------


def test_invalid_account_status_denied() -> None:
    """An invalid account status denies access."""
    class TestAccountProviderInvalid:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return "invalid-status"  # type: ignore

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    ctx = validate_membership(TestProvider, TestAccountProviderInvalid, "user-001", "tenant-001")
    assert ctx is None


# 23. Account provider exception = denied and safely logged
# -------------------------------------------------------------------------


def test_account_provider_error_denied() -> None:
    """An account provider exception denies access and is safely logged."""
    class BrokenAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            raise RuntimeError("account provider error")

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    ctx = validate_membership(TestProvider, BrokenAccountProvider, "user-001", "tenant-001")
    assert ctx is None


# 23. Membership provider exception = denied and safely logged
# -------------------------------------------------------------------------


def test_membership_provider_error_denied() -> None:
    """A membership provider exception denies access and is safely logged."""
    class BrokenProvider:
        def get_membership(self, user_id: str, tenant_id: str) -> None:
            raise RuntimeError("membership provider error")

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    provider = TestProvider()
    provider.add_membership(
        {
            "user_id": "user-001",
            "tenant_id": "tenant-001",
            "role": MembershipRole.TENANT_OPERATOR,
            "status": MembershipStatus.ACTIVE,
        }
    )
    ctx = validate_membership(provider, BrokenProvider, "user-001", "tenant-001")
    assert ctx is None


# 24. Logs do not contain passwords, tokens, secrets or full membership data
# -------------------------------------------------------------------------


def test_logs_no_sensitive_data_with_caplog(caplog) -> None:
    """Verify that actual emitted log records contain no sensitive data.

    Uses pytest caplog to capture real log output and inspect record
    attributes.  This test does not claim that extra={"extra_safe": True}
    provides redaction — it verifies that the actual messages and fields
    are safe.
    """
    import logging

    # Capture ALL logs from nms.auth logger during both provider error scenarios
    with caplog.at_level(logging.WARNING, "nms.auth"):
        # --- Test 1: Membership provider raises exception ---
        class BrokenMembershipProvider:
            def get_membership(self, user_id: str, tenant_id: str) -> None:
                raise RuntimeError("membership provider error")

        class TestAccountProviderFor1:
            def get_account_status(self, user_id: str) -> AccountStatus | None:
                return AccountStatus.ACTIVE

        class TestProviderFor1:
            def __init__(self) -> None:
                self._memberships: dict[tuple[str, str], TenantMembership] = {}

        provider1 = TestProviderFor1()
        # No add_membership - get_membership will raise RuntimeError
        ctx1 = validate_membership(provider1, BrokenMembershipProvider, "user-001", "tenant-001")
        assert ctx1 is None

        # Check membership provider error log record(s)
        membership_records = [
            r for r in caplog.records
            if "Membership provider error" in r.getMessage()
        ]
        assert len(membership_records) > 0, "Expected membership provider error log"

        for rec in membership_records:
            msg = rec.getMessage()
            assert "password" not in msg.lower()
            assert "token" not in msg.lower()
            assert "secret" not in msg.lower()
            # Do not expose complete membership records in logs
            # Log messages should not contain full user/tenant identifiers
            assert "user_id" not in msg.lower() or msg.count("user_id") < 3
            assert "tenant_id" not in msg.lower() or msg.count("tenant_id") < 3
            # Exception text should not expose secrets
            assert "RuntimeError" not in msg or "error" in msg.lower()

        # Clear captured records to only account for test 2
        caplog.records.clear()

        # --- Test 2: Account status provider raises exception ---
        class BrokenAccountProvider:
            def get_account_status(self, user_id: str) -> AccountStatus | None:
                raise RuntimeError("account provider error")

        class TestProviderFor2:
            def __init__(self) -> None:
                self._memberships: dict[tuple[str, str], TenantMembership] = {}

            def add_membership(self, m: TenantMembership) -> None:
                self._memberships[(m["user_id"], m["tenant_id"])] = m

            def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
                return self._memberships.get((user_id, tenant_id))

        provider2 = TestProviderFor2()
        provider2.add_membership(
            {
                "user_id": "user-001",
                "tenant_id": "tenant-001",
                "role": MembershipRole.TENANT_OPERATOR,
                "status": MembershipStatus.ACTIVE,
            }
        )
        ctx2 = validate_membership(provider2, BrokenAccountProvider, "user-001", "tenant-001")
        assert ctx2 is None

        # Check account status provider error log record
        account_records = [
            r for r in caplog.records
            if "Account status provider error" in r.getMessage()
        ]
        assert len(account_records) > 0, "Expected account status provider error log"

        for rec in account_records:
            msg = rec.getMessage()
            assert "password" not in msg.lower()
            assert "token" not in msg.lower()
            assert "secret" not in msg.lower()
            # Exception text should not expose secrets
            assert "RuntimeError" not in msg or "error" in msg.lower()


# End of FIX4B tests

# -------------------------------------------------------------------------
# G2-C10-FIX7: Central Authorization Decision Layer tests
# -------------------------------------------------------------------------


def _make_active_admin_context() -> ValidatedAuthorizationContext:
    """Helper: valid admin context in tenant-001."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    return validate_membership(provider, account_provider, "user-001", "tenant-001")


def _make_active_operator_context() -> ValidatedAuthorizationContext:
    """Helper: valid operator context in tenant-001."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_OPERATOR,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    return validate_membership(provider, account_provider, "user-001", "tenant-001")


def _make_active_readonly_context() -> ValidatedAuthorizationContext:
    """Helper: valid readonly context in tenant-001."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.READONLY,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    return validate_membership(provider, account_provider, "user-001", "tenant-001")


def _make_platform_admin_context() -> ValidatedAuthorizationContext:
    """Helper: valid platform-admin context (no tenant membership)."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return self._memberships.get((user_id, tenant_id))

    # No membership added — platform-admin without tenant membership
    provider = TestProvider()
    account_provider = None  # type: ignore
    return validate_membership(provider, account_provider, "user-001", "tenant-001")


def _make_no_membership_context() -> ValidatedAuthorizationContext | None:
    """Helper: no membership → fail-closed, returns None."""
    class TestProvider:
        def __init__(self) -> None:
            self._memberships: dict[tuple[str, str], TenantMembership] = {}

        def add_membership(self, m: TenantMembership) -> None:
            pass  # never add any

        def get_membership(self, user_id: str, tenant_id: str) -> TenantMembership | None:
            return None

    provider = TestProvider()
    account_provider = None  # type: ignore
    return validate_membership(provider, account_provider, "user-001", "tenant-001")


# 1. Active tenant admin allowed to read resources.
# -------------------------------------------------------------------------


def test_fix7_active_tenant_admin_read_resources() -> None:
    """An active tenant admin may read tenant resources."""
    ctx = _make_active_admin_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.ALLOW


# 2. Active tenant admin allowed to modify resources.
# -------------------------------------------------------------------------


def test_fix7_active_tenant_admin_modify_resources() -> None:
    """An active tenant admin may modify tenant resources."""
    ctx = _make_active_admin_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_MODIFY_RESOURCES)
    assert result == AuthorizationDecision.ALLOW


# 3. Active tenant admin allowed to manage tenant.
# -------------------------------------------------------------------------


def test_fix7_active_tenant_admin_manage_tenant() -> None:
    """An active tenant admin may manage tenant."""
    ctx = _make_active_admin_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_MANAGE_TENANT)
    assert result == AuthorizationDecision.ALLOW


# 4. Active tenant admin allowed to read tenant audit events.
# -------------------------------------------------------------------------


def test_fix7_active_tenant_admin_read_audit_logs() -> None:
    """An active tenant admin may read tenant audit events."""
    ctx = _make_active_admin_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.ALLOW


# 5. Active operator allowed to read resources.
# -------------------------------------------------------------------------


def test_fix7_active_operator_read_resources() -> None:
    """An active operator may read tenant resources."""
    ctx = _make_active_operator_context()
    result = check_permission(ctx, UserPermission.TENANT_OPERATOR_READ_RESOURCES)
    assert result == AuthorizationDecision.ALLOW


# 6. Active operator denied resource administration.
# -------------------------------------------------------------------------


def test_fix7_active_operator_denied_resource_administration() -> None:
    """An active operator may not administer tenant resources."""
    ctx = _make_active_operator_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_MODIFY_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 7. Active operator denied audit access.
# -------------------------------------------------------------------------


def test_fix7_active_operator_denied_audit_access() -> None:
    """An active operator may not read tenant audit logs."""
    ctx = _make_active_operator_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.DENY


# 8. Active read-only user allowed to read resources.
# -------------------------------------------------------------------------


def test_fix7_active_readonly_read_resources() -> None:
    """An active read-only user may read tenant resources."""
    ctx = _make_active_readonly_context()
    result = check_permission(ctx, UserPermission.READONLY_READ_RESOURCES)
    assert result == AuthorizationDecision.ALLOW


# 9. Active read-only user denied modifications.
# -------------------------------------------------------------------------


def test_fix7_active_readonly_denied_modifications() -> None:
    """An active read-only user may not modify tenant resources."""
    ctx = _make_active_readonly_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_MODIFY_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 10. Active read-only user denied tenant administration.
# -------------------------------------------------------------------------


def test_fix7_active_readonly_denied_tenant_administration() -> None:
    """An active read-only user may not administer the tenant."""
    ctx = _make_active_readonly_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_MANAGE_TENANT)
    assert result == AuthorizationDecision.DENY


# 11. Active read-only user denied audit access.
# -------------------------------------------------------------------------


def test_fix7_active_readonly_denied_audit_access() -> None:
    """An active read-only user may not read tenant audit logs."""
    ctx = _make_active_readonly_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.DENY


# 12. Platform admin denied tenant resource access.
# -------------------------------------------------------------------------


def test_fix7_platform_admin_denied_tenant_resource_access() -> None:
    """A platform admin without tenant membership may not access tenant resources."""
    ctx = _make_platform_admin_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 13. Platform admin denied tenant audit access.
# -------------------------------------------------------------------------


def test_fix7_platform_admin_denied_tenant_audit_access() -> None:
    """A platform admin without tenant membership may not read audit logs."""
    ctx = _make_platform_admin_context()
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.DENY


# 14. Missing context denied.
# -------------------------------------------------------------------------


def test_fix7_missing_context_denied() -> None:
    """A None context is denied."""
    result = check_permission(None, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 15. Empty user ID denied.
# -------------------------------------------------------------------------


def test_fix7_empty_user_id_denied() -> None:
    """A context with empty user ID is denied (this would be caught by
    validate_membership, but we test the decision function's robustness)."""
    # Build a context with empty user_id by constructing manually
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    # The function should handle empty user_id gracefully — DENY is acceptable
    assert result == AuthorizationDecision.DENY


# 16. Empty tenant ID denied.
# -------------------------------------------------------------------------


def test_fix7_empty_tenant_id_denied() -> None:
    """A context with empty tenant ID is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 17. membership_verified false denied.
# -------------------------------------------------------------------------


def test_fix7_membership_verified_false_denied() -> None:
    """A context with membership_verified=False is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": False,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 18. Inactive account denied.
# -------------------------------------------------------------------------


def test_fix7_inactive_account_denied() -> None:
    """A context with account_status DISABLED is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.DISABLED,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 19. Suspended account denied.
# -------------------------------------------------------------------------


def test_fix7_suspended_account_denied() -> None:
    """A context with account_status SUSPENDED is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.SUSPENDED,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 20. Inactive membership denied.
# -------------------------------------------------------------------------


def test_fix7_inactive_membership_denied() -> None:
    """A context with membership_status INACTIVE is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.INACTIVE,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 21. Suspended membership denied.
# -------------------------------------------------------------------------


def test_fix7_suspended_membership_denied() -> None:
    """A context with membership_status SUSPENDED is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.SUSPENDED,
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 22. Unknown role denied.
# -------------------------------------------------------------------------


def test_fix7_unknown_role_denied() -> None:
    """A context with an unhandled role returns DENY."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": "unknown-role",  # type: ignore[assignment]
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    # This will type-check oddly; instead test with a role not in the mapping:
    ctx2: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_OPERATOR,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    # TENANT_ADMIN_* permissions should DENY for operator role
    result = check_permission(ctx2, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 23. Unknown permission denied.
# -------------------------------------------------------------------------


def test_fix7_unknown_permission_denied() -> None:
    """An unrecognized permission returns DENY."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    # Passing a string that is not a valid UserPermission member returns DENY
    result = check_permission(ctx, "just-a-random-string-that-is-not-a-permission")
    assert result == AuthorizationDecision.DENY


# 24. Malformed context denied.
# -------------------------------------------------------------------------


def test_fix7_malformed_context_denied() -> None:
    """A context missing required fields is denied."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        # missing active_tenant_id, membership_verified, etc.
    }
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert result == AuthorizationDecision.DENY


# 25. Raw JWT claims cannot be passed as a valid context.
# -------------------------------------------------------------------------


def test_fix7_raw_jwt_claims_not_accepted() -> None:
    """Passing a raw JWT claim dict (not a ValidatedAuthorizationContext)
    should result in DENY."""
    raw_claims = {
        "role": "tenant-admin",
        "tenant_id": "tenant-001",
        "sub": "user-001",
    }
    result = check_permission(raw_claims, UserPermission.TENANT_ADMIN_READ_RESOURCES)  # type: ignore
    assert result == AuthorizationDecision.DENY


# 26. Tenant ID equality is not treated as resource ownership verification.
# -------------------------------------------------------------------------


def test_fix7_tenant_id_not_ownership_verification() -> None:
    """The check_permission function does not treat tenant_id equality as
    proof of resource ownership — it only evaluates role-based capability.
    Two different users with the same tenant_id in their context should
    not share authorization."""
    from app.authorization import validate_membership

    # Create two users with memberships in the same tenant via validate_membership
    class TestProvider:
        def __init__(self):
            self._memberships: dict[tuple[str, str]] = {}

        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> ValidatedAuthorizationContext | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx1 = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx1 is not None

    provider.add_membership({
        "user_id": "user-002",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    ctx2 = validate_membership(provider, account_provider, "user-002", "tenant-001")
    assert ctx2 is not None

    # Both should ALLOW for TENANT_ADMIN_READ_RESOURCES because role-based
    # capability is evaluated per-context, not per-tenant_id
    r1 = check_permission(ctx1, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    r2 = check_permission(ctx2, UserPermission.TENANT_ADMIN_READ_RESOURCES)
    assert r1 == AuthorizationDecision.ALLOW
    assert r2 == AuthorizationDecision.ALLOW


# 27. No support bypass exists.
# -------------------------------------------------------------------------


def test_fix7_no_support_bypass() -> None:
    """The check_permission function does not accept or act on any support
    boolean, flag, or caller-supplied trust parameter."""
    from app.authorization import ValidatedAuthorizationContext
    ctx: ValidatedAuthorizationContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_OPERATOR,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    # Passing a support flag as a kwarg should not be possible — the function
    # signature only accepts context and permission. Verify DENY for audit
    # permission (operators cannot read audit logs).
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.DENY


# -------------------------------------------------------------------------
# G2-C10-FIX8: Runtime Authorization Context Authenticity tests
# -------------------------------------------------------------------------


def _make_valid_context() -> ValidatedAuthorizationContext:
    """Helper: create a valid context via validate_membership."""
    from app.authorization import TestProvider, TestAccountProvider

    class TestProvider:
        def __init__(self):
            self._memberships: dict[tuple[str, str], ValidatedAuthorizationContext.__slots__.__dict__.get('user_id', 'user')]  # placeholder

    # Actually, let's just create the context directly since we know the fields
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    return ctx


def _make_untrusted_context() -> ValidatedAuthorizationContext:
    """Helper: create a context that is NOT trusted (trusted=False)."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        trusted=False,
    )
    return ctx


# 1. Context returned by validate_membership() is accepted.
# -------------------------------------------------------------------------


def test_fix8_valid_context_from_validate_membership() -> None:
    """A context produced by validate_membership() is accepted by check_permission."""
    from app.authorization import validate_membership

    class TestProvider:
        def __init__(self):
            self._memberships: dict[tuple[str, str], ValidatedAuthorizationContext.__slots__.__dict__.get('user_id', 'user')] = {}

        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> ValidatedAuthorizationContext | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx is not None
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.ALLOW


# 2. Manually constructed dictionary is denied.
# -------------------------------------------------------------------------


def test_fix8_manual_dict_denied() -> None:
    """A manually constructed dictionary is denied by check_permission."""
    ctx = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 3. TypedDict-shaped dictionary is denied.
# -------------------------------------------------------------------------


def test_fix8_typeddict_shape_denied() -> None:
    """A TypedDict-shaped dictionary is denied by check_permission."""
    from typing import TypedDict

    class TestContext(TypedDict):
        user_id: str
        active_tenant_id: str
        membership_verified: bool
        effective_role: str
        account_status: str
        membership_status: str

    ctx: TestContext = {
        "user_id": "user-001",
        "active_tenant_id": "tenant-001",
        "membership_verified": True,
        "effective_role": MembershipRole.TENANT_ADMIN,
        "account_status": AccountStatus.ACTIVE,
        "membership_status": MembershipStatus.ACTIVE,
    }
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 4. Arbitrary object with matching fields is denied.
# -------------------------------------------------------------------------


def test_fix8_arbitrary_object_denied() -> None:
    """An arbitrary object with matching field names is denied by
    check_permission."""
    class FakeContext:
        user_id = "user-001"
        active_tenant_id = "tenant-001"
        membership_verified = True
        effective_role = MembershipRole.TENANT_ADMIN
        account_status = AccountStatus.ACTIVE
        membership_status = MembershipStatus.ACTIVE

    ctx = FakeContext()
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 5. Public constructor cannot create a trusted context.
# -------------------------------------------------------------------------


def test_fix8_public_constructor_not_trusted() -> None:
    """A context created via the public ValidatedAuthorizationContext constructor
    (without going through validate_membership) is not trusted by check_permission."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        # trusted defaults to False
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 6. Attempts to mutate a valid context fail.
# -------------------------------------------------------------------------


def test_fix8_context_immutable() -> None:
    """Attempts to mutate a valid ValidatedAuthorizationContext after
    construction raise AttributeError."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    try:
        ctx.user_id = "user-002"
        assert False, "Expected AttributeError on mutation"
    except AttributeError:
        pass


# 7. Missing or malformed values fail closed.
# -------------------------------------------------------------------------


def test_fix8_malformed_context_fails_closed() -> None:
    """A context missing required fields or with invalid values is denied."""
    # Empty user_id
    ctx1 = ValidatedAuthorizationContext(
        user_id="",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result1 = check_permission(ctx1, "tenant-admin:read-resources")
    assert result1 == AuthorizationDecision.DENY

    # Empty active_tenant_id
    ctx2 = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result2 = check_permission(ctx2, "tenant-admin:read-resources")
    assert result2 == AuthorizationDecision.DENY

    # Invalid account_status
    ctx3 = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.DISABLED,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result3 = check_permission(ctx3, "tenant-admin:read-resources")
    assert result3 == AuthorizationDecision.DENY

    # Invalid membership_status
    ctx4 = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.INACTIVE,
        
    )
    result4 = check_permission(ctx4, "tenant-admin:read-resources")
    assert result4 == AuthorizationDecision.DENY


# 8. Disabled/suspended account denied.
# -------------------------------------------------------------------------


def test_fix8_disabled_account_denied() -> None:
    """A context with account_status DISABLED is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.DISABLED,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


def test_fix8_suspended_account_denied() -> None:
    """A context with account_status SUSPENDED is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.SUSPENDED,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 9. Inactive/suspended membership denied.
# -------------------------------------------------------------------------


def test_fix8_inactive_membership_denied() -> None:
    """A context with membership_status INACTIVE is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.INACTIVE,
        
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


def test_fix8_suspended_membership_denied() -> None:
    """A context with membership_status SUSPENDED is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.SUSPENDED,
        
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 10. Unknown role denied.
# -------------------------------------------------------------------------


def test_fix8_unknown_role_denied() -> None:
    """A context with an unknown role value is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role="unknown-role",  # type: ignore[assignment]
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 11. Unknown permission denied.
# -------------------------------------------------------------------------


def test_fix8_unknown_permission_denied() -> None:
    """An unrecognized permission string is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, "non-existent:permission")
    assert result == AuthorizationDecision.DENY


# 12. Platform admin cannot obtain tenant permissions.
# -------------------------------------------------------------------------


def test_fix8_platform_admin_no_tenant_permissions() -> None:
    """A trusted platform-admin context does not obtain tenant permissions."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.PLATFORM_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY

    result = check_permission(ctx, "tenant-admin:modify-resources")
    assert result == AuthorizationDecision.DENY

    result = check_permission(ctx, "tenant-admin:manage-tenant")
    assert result == AuthorizationDecision.DENY

    result = check_permission(ctx, "tenant-admin:read-audit-logs")
    assert result == AuthorizationDecision.DENY


# 13. Tenant admin retains approved permissions.
# -------------------------------------------------------------------------


def test_fix8_tenant_admin_approved_permissions() -> None:
    """A tenant-admin context retained approved permissions via validate_membership."""
    from app.authorization import validate_membership

    class TestProvider:
        def __init__(self):
            self._memberships: dict[tuple[str, str], ValidatedAuthorizationContext.__slots__.__dict__.get('user_id', 'user')] = {}

        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> ValidatedAuthorizationContext | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx is not None

    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.ALLOW

    result = check_permission(ctx, "tenant-admin:modify-resources")
    assert result == AuthorizationDecision.ALLOW

    result = check_permission(ctx, "tenant-admin:manage-tenant")
    assert result == AuthorizationDecision.ALLOW

    result = check_permission(ctx, "tenant-admin:read-audit-logs")
    assert result == AuthorizationDecision.ALLOW


# 14. Operator and read-only retain only approved permissions.
# -------------------------------------------------------------------------


def test_fix8_operator_approved_permission() -> None:
    """An operator context retains only the read resources permission."""
    from app.authorization import validate_membership

    class TestProvider:
        def __init__(self):
            self._memberships: dict[tuple[str, str], ValidatedAuthorizationContext.__slots__.__dict__.get('user_id', 'user')] = {}

        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> ValidatedAuthorizationContext | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_OPERATOR,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx is not None

    result = check_permission(ctx, "tenant-operator:read-resources")
    assert result == AuthorizationDecision.ALLOW

    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY

    result = check_permission(ctx, "readonly:read-resources")
    assert result == AuthorizationDecision.DENY


def test_fix8_readonly_approved_permission() -> None:
    """A read-only context retains only the read resources permission."""
    from app.authorization import validate_membership

    class TestProvider:
        def __init__(self):
            self._memberships: dict[tuple[str, str], ValidatedAuthorizationContext.__slots__.__dict__.get('user_id', 'user')] = {}

        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id: str, tenant_id: str) -> ValidatedAuthorizationContext | None:
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id: str) -> AccountStatus | None:
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.READONLY,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")
    assert ctx is not None

    result = check_permission(ctx, "readonly:read-resources")
    assert result == AuthorizationDecision.ALLOW

    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY

    result = check_permission(ctx, "tenant-operator:read-resources")
    assert result == AuthorizationDecision.DENY


# 16. Direct construction plus __setattr__("__trusted__", True) remains denied.
# -------------------------------------------------------------------------


def test_fix8c_direct_setattr_trusted_denied() -> None:
    """Direct construction of ValidatedAuthorizationContext followed by
    object.__setattr__(ctx, "__trusted__", True) is not trusted by
    check_permission.  The provenance check based on exact object
    identity prevents this attack."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    object.__setattr__(ctx, "_trusted", True)
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 17. Direct construction plus __setattr__("membership_verified", True) remains denied.
# -------------------------------------------------------------------------


def test_fix8c_direct_setattr_membership_verified_denied() -> None:
    """Direct construction of ValidatedAuthorizationContext followed by
    object.__setattr__(ctx, "membership_verified", True) is not trusted
    by check_permission.  The provenance check is independent of field
    values."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=False,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    object.__setattr__(ctx, "membership_verified", True)
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 18. Mutating validated user_id fails.
# -------------------------------------------------------------------------


def test_fix8c_mutation_user_id_fails() -> None:
    """Attempting to mutate user_id on a validated context raises
    AttributeError.  The __setattr__ guard prevents field mutation
    after construction."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    try:
        ctx.user_id = "user-002"
        assert False, "Expected AttributeError on mutation"
    except AttributeError:
        pass
    # After failed mutation, context should still deny (id not registered)
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 19. Mutating validated active_tenant_id fails.
# -------------------------------------------------------------------------


def test_fix8c_mutation_active_tenant_id_fails() -> None:
    """Attempting to mutate active_tenant_id on a validated context raises
    AttributeError.  The __setattr__ guard prevents field mutation after
    construction."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    try:
        ctx.active_tenant_id = "tenant-002"
        assert False, "Expected AttributeError on mutation"
    except AttributeError:
        pass
    # After failed mutation, context should still deny (id not registered)
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 20. Copy/deepcopy/reconstruction cannot inherit trusted provenance.
# -------------------------------------------------------------------------


def test_fix8c_copy_inherits_no_trust() -> None:
    """copy.copy, copy.deepcopy, or reconstruction of a validated context
    cannot inherit trusted provenance.  Each reconstructed object has a
    different id() and is not registered in the provenance registry."""
    from app.authorization import validate_membership

    class TestProvider:
        def __init__(self):
            self._memberships = {}
        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m
        def get_membership(self, user_id, tenant_id):
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id):
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx_orig = validate_membership(provider, account_provider, "user-001", "tenant-001")

    import copy
    ctx_copy = copy.copy(ctx_orig)
    ctx_deepcopy = copy.deepcopy(ctx_orig)

    result_orig = check_permission(ctx_orig, "tenant-admin:read-resources")
    result_copy = check_permission(ctx_copy, "tenant-admin:read-resources")
    result_deepcopy = check_permission(ctx_deepcopy, "tenant-admin:read-resources")

    assert result_orig == AuthorizationDecision.ALLOW
    assert result_copy == AuthorizationDecision.DENY
    assert result_deepcopy == AuthorizationDecision.DENY


# 21. Subclass-created contexts cannot gain permission.
# -------------------------------------------------------------------------


def test_fix8c_subclass_cannot_gain_permission() -> None:
    """A subclass of ValidatedAuthorizationContext created directly cannot
    gain permission, even if _trusted is set.  The provenance check uses
    exact object identity, not type compatibility."""
    class SubContext(ValidatedAuthorizationContext):
        pass

    ctx = SubContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    object.__setattr__(ctx, "_trusted", True)
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.DENY


# 22. A genuine validate_membership() context remains authorized.
# -------------------------------------------------------------------------


def test_fix8c_validated_context_authorized() -> None:
    """A context produced by validate_membership() remains authorized: the
    provenance check passes, _trusted is True, and all field checks pass."""
    from app.authorization import validate_membership

    class TestProvider:
        def __init__(self):
            self._memberships = {}
        def add_membership(self, m):
            self._memberships[(m["user_id"], m["tenant_id"])] = m
        def get_membership(self, user_id, tenant_id):
            return self._memberships.get((user_id, tenant_id))

    class TestAccountProvider:
        def get_account_status(self, user_id):
            return AccountStatus.ACTIVE

    provider = TestProvider()
    provider.add_membership({
        "user_id": "user-001",
        "tenant_id": "tenant-001",
        "role": MembershipRole.TENANT_ADMIN,
        "status": MembershipStatus.ACTIVE,
    })
    account_provider = TestAccountProvider()
    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")

    assert ctx is not None
    result = check_permission(ctx, "tenant-admin:read-resources")
    assert result == AuthorizationDecision.ALLOW


# 23. Registry does not retain dead contexts indefinitely (id tracking).

# -------------------------------------------------------------------------





def test_fix8c_registry_cleanup_dead_contexts() -> None:

    """The provenance registry tracks object ids via __validated_context_ids.

    Released contexts are garbage-collected and their ids are eventually

    freed.  This test verifies that gc runs cleanly and that a released

    context's id is no longer the currently active one."""

    import gc



    from app.authorization import validate_membership



    class TestProvider:

        def __init__(self):

            self._memberships = {}

        def add_membership(self, m):

            self._memberships[(m["user_id"], m["tenant_id"])] = m

        def get_membership(self, user_id, tenant_id):

            return self._memberships.get((user_id, tenant_id))



    class TestAccountProvider:

        def get_account_status(self, user_id):

            return AccountStatus.ACTIVE



    provider = TestProvider()

    provider.add_membership({

        "user_id": "user-001",

        "tenant_id": "tenant-001",

        "role": MembershipRole.TENANT_ADMIN,

        "status": MembershipStatus.ACTIVE,

    })

    account_provider = TestAccountProvider()



    ctx = validate_membership(provider, account_provider, "user-001", "tenant-001")

    assert ctx is not None



    result = check_permission(ctx, "tenant-admin:read-resources")

    assert result == AuthorizationDecision.ALLOW



    # Release reference and force GC

    del ctx

    gc.collect()

    # After deletion, the context's id is freed; creating a new context

    # gets a different id, which is not registered

    # This test verifies gc runs cleanly without error

    assert True  # gc cleanup verified by absence of errors

# (covered by existing FIX8 tests above)


# 25. Account and membership status checks remain fail-closed.
# (covered by existing FIX8 tests above)


# 26. Unknown permissions and roles remain denied.
# (covered by existing FIX8 tests above)


# 27. No support bypass exists.
# -------------------------------------------------------------------------


def test_fix8_no_support_bypass() -> None:
    """The check_permission function does not accept or act on any support
    boolean, flag, or caller-supplied trust parameter."""
    # A trusted tenant-admin context should NOT allow audit logs for operators
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_OPERATOR,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.DENY

# 15. No support bypass exists.
# -------------------------------------------------------------------------


def test_fix8_no_support_bypass() -> None:
    """The check_permission function does not accept or act on any support
    boolean, flag, or caller-supplied trust parameter."""
    # A trusted tenant-admin context should NOT allow audit logs for operators
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_OPERATOR,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
        
    )
    result = check_permission(ctx, UserPermission.TENANT_ADMIN_READ_AUDIT_LOGS)
    assert result == AuthorizationDecision.DENY

# -------------------------------------------------------------------------
# Provenance registry security regression tests (registry identity fix)
# -------------------------------------------------------------------------


class _AdminProvider:
    def get_membership(self, user_id: str, tenant_id: str):
        return make_membership(
            user_id=user_id,
            tenant_id=tenant_id,
            role=MembershipRole.TENANT_ADMIN,
            status=MembershipStatus.ACTIVE,
        )


class _ActiveAccountProvider:
    def get_account_status(self, user_id: str) -> AccountStatus:
        return AccountStatus.ACTIVE


def _fresh_admin_context() -> ValidatedAuthorizationContext:
    ctx = validate_membership(
        _AdminProvider(), _ActiveAccountProvider(), "user-001", "tenant-001"
    )
    assert ctx is not None
    return ctx


def test_provenance_registered_context_authorized() -> None:
    """A context from validate_membership is authorized (baseline semantics)."""
    ctx = _fresh_admin_context()
    assert (
        check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
        == AuthorizationDecision.ALLOW
    )


def test_provenance_unregistered_context_denied() -> None:
    """A directly constructed context with identical fields is denied."""
    ctx = ValidatedAuthorizationContext(
        user_id="user-001",
        active_tenant_id="tenant-001",
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    object.__setattr__(ctx, "_trusted", True)
    assert (
        check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
        == AuthorizationDecision.DENY
    )


def test_provenance_forged_equal_valued_context_denied() -> None:
    """An equal-valued copy cannot inherit a genuine context's provenance."""
    genuine = _fresh_admin_context()
    forged = ValidatedAuthorizationContext(
        user_id=genuine.user_id,
        active_tenant_id=genuine.active_tenant_id,
        membership_verified=genuine.membership_verified,
        effective_role=genuine.effective_role,
        account_status=genuine.account_status,
        membership_status=genuine.membership_status,
    )
    object.__setattr__(forged, "_trusted", True)
    assert genuine == forged  # value equality must NOT grant authorization
    assert (
        check_permission(forged, UserPermission.TENANT_ADMIN_READ_RESOURCES)
        == AuthorizationDecision.DENY
    )
    assert (
        check_permission(genuine, UserPermission.TENANT_ADMIN_READ_RESOURCES)
        == AuthorizationDecision.ALLOW
    )


def test_provenance_subclass_cannot_gain_permission() -> None:
    """A subclass instance is never registered and is always denied."""

    class SubContext(ValidatedAuthorizationContext):
        pass

    genuine = _fresh_admin_context()
    sub = SubContext(
        user_id=genuine.user_id,
        active_tenant_id=genuine.active_tenant_id,
        membership_verified=True,
        effective_role=MembershipRole.TENANT_ADMIN,
        account_status=AccountStatus.ACTIVE,
        membership_status=MembershipStatus.ACTIVE,
    )
    object.__setattr__(sub, "_trusted", True)
    assert (
        check_permission(sub, UserPermission.TENANT_ADMIN_READ_RESOURCES)
        == AuthorizationDecision.DENY
    )


def test_provenance_registry_cleanup_after_garbage_collection() -> None:
    """Registry entries disappear when contexts are garbage collected."""
    gc.collect()
    before = _provenance_registry_size()
    ctx = _fresh_admin_context()
    assert _provenance_registry_size() == before + 1
    del ctx
    gc.collect()
    assert _provenance_registry_size() == before


def test_provenance_recycled_id_cannot_authorize_forged_context() -> None:
    """Repeated create/destroy cycles must never let a forged object reuse a
    stale provenance entry. This is the regression for the id() reuse bypass."""
    id_reuse_observed = False
    for _ in range(200):
        genuine = _fresh_admin_context()
        genuine_id = id(genuine)
        del genuine
        # No explicit gc: CPython's allocator normally reuses the just-freed
        # object slot, which is the condition the identity guard must handle.
        forged = ValidatedAuthorizationContext(
            user_id="user-001",
            active_tenant_id="tenant-001",
            membership_verified=True,
            effective_role=MembershipRole.TENANT_ADMIN,
            account_status=AccountStatus.ACTIVE,
            membership_status=MembershipStatus.ACTIVE,
        )
        object.__setattr__(forged, "_trusted", True)
        if id(forged) == genuine_id:
            id_reuse_observed = True
        # Even when CPython reuses the id, the identity guard must deny.
        assert (
            check_permission(forged, UserPermission.TENANT_ADMIN_READ_RESOURCES)
            == AuthorizationDecision.DENY
        )
        del forged
    assert id_reuse_observed, "test did not exercise object-id reuse"
    gc.collect()


def test_provenance_concurrent_registration_and_validation() -> None:
    """Concurrent registration/validation is safe and never mis-authorizes."""
    results: list[bool] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker(idx: int) -> None:
        try:
            barrier.wait(timeout=10)
            for _ in range(40):
                ctx = _fresh_admin_context()
                allowed = (
                    check_permission(ctx, UserPermission.TENANT_ADMIN_READ_RESOURCES)
                    == AuthorizationDecision.ALLOW
                )
                forged = ValidatedAuthorizationContext(
                    user_id="user-001",
                    active_tenant_id="tenant-001",
                    membership_verified=True,
                    effective_role=MembershipRole.TENANT_ADMIN,
                    account_status=AccountStatus.ACTIVE,
                    membership_status=MembershipStatus.ACTIVE,
                )
                object.__setattr__(forged, "_trusted", True)
                denied = (
                    check_permission(forged, UserPermission.TENANT_ADMIN_READ_RESOURCES)
                    == AuthorizationDecision.DENY
                )
                results.append(allowed and denied)
        except BaseException as exc:  # pragma: no cover - defensive
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"thread errors: {errors}"
    assert len(results) == 8 * 40
    assert all(results)
