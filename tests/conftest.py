from __future__ import annotations

import base64

import pytest
from pydantic import SecretStr

from ebuilder.config import (
    AppSettings,
    DatabaseSettings,
    Environment,
    SecuritySettings,
    Settings,
    TelegramSettings,
)

# 32 zero-ish bytes, urlsafe base64; never used outside tests.
TEST_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"t" * 32).decode()


@pytest.fixture
def settings() -> Settings:
    """Fully explicit settings: tests must never depend on the host environment or .env."""
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        app=AppSettings(env=Environment.TEST),
        db=DatabaseSettings(password=SecretStr("test")),
        telegram=TelegramSettings(
            platform_bot_token=SecretStr("123456:TEST"),
            platform_webhook_secret=SecretStr("s" * 32),
            tenant_webhook_key=SecretStr("w" * 32),
        ),
        security=SecuritySettings(
            token_encryption_key=SecretStr(TEST_ENCRYPTION_KEY),
            access_code_key=SecretStr("a" * 32),
        ),
    )
