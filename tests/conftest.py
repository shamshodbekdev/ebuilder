from __future__ import annotations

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
        ),
        security=SecuritySettings(token_encryption_key=SecretStr("k" * 44)),
    )
