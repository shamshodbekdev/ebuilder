"""Typed application settings.

This is the only module allowed to read environment variables. Everything else receives a
``Settings`` instance through dependency injection, which keeps configuration explicit and makes
tests independent of the host environment.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cached_property

from pydantic import BaseModel, Field, HttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    CONSOLE = "console"
    JSON = "json"


class AppSettings(BaseModel):
    env: Environment = Environment.LOCAL
    public_url: HttpUrl = HttpUrl("https://ebuilder.uz")
    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.JSON


class DatabaseSettings(BaseModel):
    host: str = "localhost"
    port: int = 5432
    user: str = "ebuilder"
    password: SecretStr
    name: str = "ebuilder"
    pool_size: int = Field(default=10, ge=1)
    echo: bool = False

    @cached_property
    def url(self) -> URL:
        """Build the DSN with ``URL.create`` so special characters in passwords are escaped."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.name,
        )


class RedisSettings(BaseModel):
    url: SecretStr = SecretStr("redis://localhost:6379/0")


class TelegramSettings(BaseModel):
    platform_bot_token: SecretStr
    # Sent by Telegram in X-Telegram-Bot-Api-Secret-Token for the platform bot webhook.
    platform_webhook_secret: SecretStr = Field(min_length=32)


class SecuritySettings(BaseModel):
    # 32-byte AES-GCM key, urlsafe-base64 encoded; used to encrypt tenant bot tokens at rest.
    token_encryption_key: SecretStr


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
        frozen=True,
    )

    app: AppSettings = AppSettings()
    db: DatabaseSettings
    redis: RedisSettings = RedisSettings()
    telegram: TelegramSettings
    security: SecuritySettings
