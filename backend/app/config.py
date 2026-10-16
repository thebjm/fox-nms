"""Phase 1 configuration: environment-only, no secrets, no database."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    app_env: str = os.environ.get("APP_ENV", "dev")
    # Single source of truth for the application version (API_VERSION).
    api_version: str = os.environ.get("API_VERSION", "0.1.0-phase1")
    cors_origins: tuple = tuple(
        o.strip()
        for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",")
        if o.strip()
    )


settings = Settings()
