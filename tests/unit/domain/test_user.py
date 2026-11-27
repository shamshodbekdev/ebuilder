from __future__ import annotations

import pytest

from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.users.entities import TelegramUserId, User, UserBannedError


def make(**kw: object) -> User:
    return User(telegram_id=TelegramUserId(42), first_name="Ali", **kw)  # type: ignore[arg-type]


def test_unsupported_language_falls_back_to_default() -> None:
    assert make(language="de").language == "uz"
    assert make(language="ru").language == "ru"


def test_telegram_id_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        User(telegram_id=TelegramUserId(0), first_name="x")


def test_ban_blocks_activity() -> None:
    user = make()
    user.ensure_active()
    user.ban()
    with pytest.raises(UserBannedError):
        user.ensure_active()
    user.unban()
    user.ensure_active()


def test_update_profile_reports_changes() -> None:
    user = make(username="ali")
    assert user.update_profile(first_name="Ali", username="ali") is False
    assert user.update_profile(first_name="Ali", username="ali_new") is True
    assert user.username == "ali_new"
