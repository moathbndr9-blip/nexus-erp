from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    app_env: str = os.getenv("APP_ENV", "development")
    secret_key: str = os.getenv(
        "NEXUS_SECRET_KEY",
        "development-only-secret-change-before-production-please",
    )
    database_url: str = os.getenv("NEXUS_DATABASE_URL", "sqlite:///./nexus_erp.db")
    admin_email: str = os.getenv("NEXUS_ADMIN_EMAIL", "admin@nexus.local")
    admin_password: str = os.getenv("NEXUS_ADMIN_PASSWORD", "ChangeMe123!")
    session_hours: int = int(os.getenv("NEXUS_SESSION_HOURS", "12"))

    @property
    def production(self) -> bool:
        return self.app_env.lower() == "production"


settings = Settings()
