"""Pytest configuration for NMS backend tests.

Sets the test-only JWT secret so that JWT signature verification functions
work correctly during testing without affecting production behavior.
"""

import os

# Set a test-only JWT secret.  This must be set before any test module
# imports app.auth, because auth.py reads APP_JWT_SECRET at import time.
# The value is chosen to be a clear test identifier (not a production secret)
# and is never committed to version control or included in reports.
os.environ["APP_JWT_SECRET"] = "test-jwt-secret-isolation-phase10"


def pytest_configure(config):
    """Ensure the test secret is set before any test runs."""
    # The env var is already set at module level above.
    # This hook can be used for additional setup if needed.
    pass