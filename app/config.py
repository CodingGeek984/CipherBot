"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """PacerBot settings validated with pydantic-settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str = Field(..., alias="BOT_TOKEN")
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/PacerBot",
        alias="DATABASE_URL",
    )
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    default_timezone: str = Field(default="UTC", alias="DEFAULT_TIMEZONE")
    default_digest_hour: int | None = Field(default=9, alias="DEFAULT_DIGEST_HOUR")
    retro_weekday: int = Field(default=6, ge=0, le=6, alias="RETRO_WEEKDAY")
    retro_hour: int = Field(default=20, ge=0, le=23, alias="RETRO_HOUR")
    support_cooldown_hours: int = Field(default=4, ge=1, alias="SUPPORT_COOLDOWN_HOURS")

    @field_validator("default_digest_hour", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if value == "":
            return None
        return value

    @field_validator("default_digest_hour")
    @classmethod
    def _validate_digest_hour(cls, value: int | None) -> int | None:
        if value is not None and not (0 <= value <= 23):
            raise ValueError("DEFAULT_DIGEST_HOUR must be between 0 and 23")
        return value

    @field_validator("database_url")
    @classmethod
    def _ensure_asyncpg(cls, value: str) -> str:
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
