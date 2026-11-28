from __future__ import annotations

import base64

import pytest
from pydantic import SecretStr, ValidationError

from ebuilder.config import (
    DatabaseSettings,
    HumoSettings,
    SecuritySettings,
    Settings,
    TelegramSettings,
)
from tests.conftest import TEST_ENCRYPTION_KEY


def test_settings_load_from_nested_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB__PASSWORD", "pw")
    monkeypatch.setenv("DB__HOST", "postgres")
    monkeypatch.setenv("TELEGRAM__PLATFORM_BOT_TOKEN", "1:abc")
    monkeypatch.setenv("TELEGRAM__PLATFORM_WEBHOOK_SECRET", "x" * 32)
    monkeypatch.setenv("TELEGRAM__TENANT_WEBHOOK_KEY", "y" * 32)
    monkeypatch.setenv("SECURITY__TOKEN_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    monkeypatch.setenv("SECURITY__ACCESS_CODE_KEY", "a" * 32)

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.db.host == "postgres"
    assert settings.db.password.get_secret_value() == "pw"
    assert settings.telegram.admin_id is None

    monkeypatch.setenv("TELEGRAM__ADMIN_ID", "6586600123")
    assert Settings(_env_file=None).telegram.admin_id == 6586600123  # type: ignore[call-arg]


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
            platform_bot_token=SecretStr("1:a"),
            platform_webhook_secret=SecretStr("short"),
            tenant_webhook_key=SecretStr("y" * 32),
        )


def test_humo_session_is_optional_until_login(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {
        "DB__PASSWORD": "pw",
        "TELEGRAM__PLATFORM_BOT_TOKEN": "1:abc",
        "TELEGRAM__PLATFORM_WEBHOOK_SECRET": "x" * 32,
        "TELEGRAM__TENANT_WEBHOOK_KEY": "y" * 32,
        "SECURITY__TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
        "SECURITY__ACCESS_CODE_KEY": "a" * 32,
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


@pytest.mark.parametrize("bad", ["k", "not base64!!", base64.urlsafe_b64encode(b"x" * 16).decode()])
def test_encryption_key_must_be_32_bytes_base64(bad: str) -> None:
    with pytest.raises(ValidationError):
        SecuritySettings(token_encryption_key=SecretStr(bad), access_code_key=SecretStr("a" * 32))


def test_access_code_key_must_be_long() -> None:
    with pytest.raises(ValidationError, match="access_code_key"):
        SecuritySettings(
            token_encryption_key=SecretStr(TEST_ENCRYPTION_KEY), access_code_key=SecretStr("short")
        )


def test_retired_keys_parse_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    old1 = base64.urlsafe_b64encode(b"1" * 32).decode()
    old2 = base64.urlsafe_b64encode(b"2" * 32).decode()
    monkeypatch.setenv("DB__PASSWORD", "pw")
    monkeypatch.setenv("TELEGRAM__PLATFORM_BOT_TOKEN", "1:abc")
    monkeypatch.setenv("TELEGRAM__PLATFORM_WEBHOOK_SECRET", "x" * 32)
    monkeypatch.setenv("TELEGRAM__TENANT_WEBHOOK_KEY", "y" * 32)
    monkeypatch.setenv("SECURITY__TOKEN_ENCRYPTION_KEY", TEST_ENCRYPTION_KEY)
    monkeypatch.setenv("SECURITY__ACCESS_CODE_KEY", "a" * 32)
    monkeypatch.setenv("SECURITY__TOKEN_ENCRYPTION_RETIRED_KEYS", f"{old1}, {old2}")
    current, retired = Settings(_env_file=None).security.encryption_keys()  # type: ignore[call-arg]
    assert current == b"t" * 32
    assert retired == [b"1" * 32, b"2" * 32]


@pytest.mark.parametrize("bad", [0, -5])
def test_admin_id_must_be_a_user_id(bad: int) -> None:
    with pytest.raises(ValidationError):
        TelegramSettings(
            platform_bot_token=SecretStr("1:a"),
            platform_webhook_secret=SecretStr("x" * 32),
            tenant_webhook_key=SecretStr("y" * 32),
            admin_id=bad,
        )
