"""Typed application settings.

This is the only module allowed to read environment variables. Everything else receives a
``Settings`` instance through dependency injection, which keeps configuration explicit and makes
tests independent of the host environment.
"""

from __future__ import annotations

from enum import StrEnum
from functools import cached_property

from pydantic import BaseModel, Field, HttpUrl, SecretStr, field_validator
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


class CheckoutSettings(BaseModel):
    """Checkout.uz merchant API v2 (Click, Payme, Plum, ...)."""

    api_key: SecretStr  # "Kassa kaliti" from the checkout.uz shop settings
    base_url: HttpUrl = HttpUrl("https://checkout.uz/api/v2")
    # Our own secret, used to sign per-deposit webhook URLs. Checkout.uz does not sign its
    # webhooks, so this is what stops forged callbacks from reaching the confirmation logic.
    webhook_secret: SecretStr = Field(min_length=32)
    invoice_ttl_seconds: int = Field(default=3600, ge=60, le=432_000)
    return_url: HttpUrl | None = None
    timeout_seconds: float = Field(default=15.0, gt=0)


class HumoSettings(BaseModel):
    """HUMO card auto-pay through a Telethon user session (humo_auto_pay)."""

    api_id: int
    api_hash: SecretStr
    # Telethon StringSession; kept in the environment because containers have a read-only FS.
    # Empty until created with `ebuilder-humo login`; the listener refuses to start without it.
    session_string: SecretStr | None = None
    card_number: str = Field(pattern=r"^\d{16}$")  # shown to users as the transfer target
    card_holder: str
    bot_username: str = "@HUMOcardbot"
    deposit_ttl_minutes: int = Field(default=15, ge=5, le=120)
    # Pending deposits stay matchable this long after expiry, to catch slow transfers.
    late_payment_grace_minutes: int = Field(default=30, ge=0, le=1440)

    @field_validator("session_string", mode="before")
    @classmethod
    def _empty_session_is_none(cls, value: object) -> object:
        # `HUMO__SESSION_STRING=` (left blank before login) must mean "no session".
        return None if isinstance(value, str) and not value.strip() else value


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
    # Payment providers are optional: a provider is enabled only when its settings are present.
    checkout: CheckoutSettings | None = None
    humo: HumoSettings | None = None
