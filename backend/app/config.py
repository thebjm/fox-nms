"""Phase 1 configuration: environment-only, secrets never logged.

Database mode is opt-in.  DATABASE_ENABLED defaults to false so the
existing no-database Phase 1 workflow is preserved.
"""

import os
from pathlib import Path
from dataclasses import dataclass, field

# Base directory resolved from the repository root (two levels up from this file)
_BASE_DIR = Path(__file__).resolve().parent.parent.parent

def _database_enabled() -> bool:
    """Parse DATABASE_ENABLED strictly. Invalid values fail closed at load time."""
    raw = os.environ.get("DATABASE_ENABLED")
    if raw is None:
        return False
    value = raw.strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    raise ValueError("DATABASE_ENABLED must be 'true' or 'false'")


# Never store secrets in code.  All values are read from environment variables
# with sensible defaults.  Production secrets (signing keys, passwords) must be
# injected via the environment at deployment time and never checked into
# version control.
@dataclass(frozen=True)
class Settings:
    """Configuration read from process environment only."""
    app_env: str = os.environ.get("APP_ENV", "dev")
    # Single source of truth for the application version (API_VERSION).
    api_version: str = os.environ.get("API_VERSION", "0.1.0-phase1")
    # CORS origins are read from environment; never hard‑code origins in code.
    cors_origins: tuple = field(
        default_factory=lambda: tuple(
            o.strip()
            for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",")
            if o.strip()
        )
    )
    # -----------------------------------------------------------------
    # Password‑hashing parameters – intentionally left as constants so they
    # can be overridden by environment if a future rotation is required.
    # Never log or expose these values.
    # -----------------------------------------------------------------
    #: bcrypt automatically uses a work factor of 12 (2^12 iterations).  This
    #: provides strong resistance against brute‑force attacks while staying
    #: within typical CPU constraints for an authentication use‑case.
    password_hash_iterations: int = 12

    # Database infrastructure is disabled by default.  These fields control
    # connection-pool infrastructure only; no schema or table access is implied.
    # repr=False keeps credentials out of accidental logging of Settings.
    database_enabled: bool = field(default_factory=_database_enabled)
    database_url: str = field(default_factory=lambda: os.environ.get("DATABASE_URL", ""), repr=False)
    db_pool_min_size: int = 1
    db_pool_max_size: int = 10


# -----------------------------------------------------------------
# Helper: resolve the repository root so that relative‑path defaults can be
# expressed without hard‑coding absolute paths.  The layout is:
#   /home/nmsadmin/projects/nms/          (repository root)
#   /home/nmsadmin/projects/nms/backend/  (backend source)
#   /home/nmsadmin/projects/nms/backend/app/   (application source)
# -----------------------------------------------------------------
def _repo_root() -> Path:
    # Two parents up from app/ gives the repository root.
    return Path(__file__).resolve().parent.parent.parent


# -----------------------------------------------------------------
# OPTIONAL: handy constants that some downstream code may import.
# -----------------------------------------------------------------
REPO_ROOT = _repo_root()

settings = Settings()
