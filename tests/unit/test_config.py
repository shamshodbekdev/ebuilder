from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from ebuilder.config import DatabaseSettings, Settings, TelegramSettings


def test_settings_load_from_nested_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB__PASSWORD", "pw")
    monkeypatch.setenv("DB__HOST", "postgres")
    monkeypatch.setenv("TELEGRAM__PLATFORM_BOT_TOKEN", "1:abc")
    monkeypatch.setenv("TELEGRAM__PLATFORM_WEBHOOK_SECRET", "x" * 32)
    monkeypatch.setenv("SECURITY__TOKEN_ENCRYPTION_KEY", "k")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.db.host == "postgres"
    assert settings.db.password.get_secret_value() == "pw"


def test_missing_required_secret_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("DB__PASSWORD", "TELEGRAM__PLATFORM_BOT_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_database_url_escapes_special_characters() -> None:
    db = DatabaseSettings(password=SecretStr("p@ss/w:rd"), host="pg")
    rendered = db.url.render_as_string(hide_password=False)
    assert rendered == "postgresql+asyncpg://ebuilder:p%40ss%2Fw%3Ard@pg:5432/ebuilder"


def test_secrets_are_hidden_in_repr(settings: Settings) -> None:
    assert "TEST" not in repr(settings.telegram)


def test_short_webhook_secret_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TelegramSettings(
            platform_bot_token=SecretStr("1:a"), platform_webhook_secret=SecretStr("short")
        )
