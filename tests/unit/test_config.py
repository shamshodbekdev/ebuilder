from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from ebuilder.config import DatabaseSettings, HumoSettings, Settings, TelegramSettings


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


def test_humo_session_is_optional_until_login(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "DB__PASSWORD": "pw",
        "TELEGRAM__PLATFORM_BOT_TOKEN": "1:abc",
        "TELEGRAM__PLATFORM_WEBHOOK_SECRET": "x" * 32,
        "SECURITY__TOKEN_ENCRYPTION_KEY": "k",
        "HUMO__API_ID": "123",
        "HUMO__API_HASH": "hash",
        "HUMO__CARD_NUMBER": "9860123412341234",
        "HUMO__CARD_HOLDER": "TEST",
    }.items():
        monkeypatch.setenv(key, value)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.humo is not None
    assert settings.humo.session_string is None


def test_humo_card_number_must_be_16_digits() -> None:
    with pytest.raises(ValidationError):
        HumoSettings(api_id=1, api_hash=SecretStr("h"), card_number="9860 1234", card_holder="T")


def test_empty_humo_session_counts_as_missing() -> None:
    cfg = HumoSettings(
        api_id=1,
        api_hash=SecretStr("h"),
        session_string="",  # type: ignore[arg-type]
        card_number="9860123412341234",
        card_holder="T",
    )
    assert cfg.session_string is None
