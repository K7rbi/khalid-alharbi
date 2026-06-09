"""Application configuration loaded from environment / .env file."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database
    database_url: str = "sqlite:///./attendance.db"

    # Auth
    secret_key: str = "change-me-to-a-long-random-string"
    access_token_expire_minutes: int = 480
    algorithm: str = "HS256"

    # WhatsApp Business Cloud API
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v21.0"

    # Claude
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-4-8"

    # Business rules
    escalation_threshold_days: int = 3
    default_language: str = "en"
    daily_run_hour: int = 8
    daily_run_minute: int = 0

    # Paths
    inbox_dir: str = "./inbox"
    reports_dir: str = "./reports"

    @property
    def whatsapp_enabled(self) -> bool:
        """True when real WhatsApp credentials are configured (else MOCK mode)."""
        return bool(self.whatsapp_token and self.whatsapp_phone_number_id)

    @property
    def claude_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    def ensure_dirs(self) -> None:
        for d in (self.inbox_dir, self.reports_dir):
            Path(d).mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
