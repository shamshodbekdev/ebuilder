from __future__ import annotations

import pytest

from ebuilder.application.users.account import GetAccountSummary, ListMyBots, SetLanguage
from ebuilder.application.users.register_user import RegisterUser, TelegramProfile
from ebuilder.domain.shared.errors import NotFoundError, ValidationError
from ebuilder.domain.users.entities import UserId
from tests.fakes import FakeDatabase, FakeUnitOfWork


def profile(**kw: object) -> TelegramProfile:
    fields: dict[str, object] = {
        "telegram_id": 77,
        "first_name": "Ali",
        "username": "ali",
        "language_code": "ru",
    }
    fields.update(kw)
    return TelegramProfile(**fields)  # type: ignore[arg-type]


async def test_first_contact_creates_user_with_language() -> None:
    db = FakeDatabase()
    user = await RegisterUser(FakeUnitOfWork(db))(profile())
    assert (user.telegram_id, user.language) == (77, "ru")
    assert db.balance(user.id) == 0


@pytest.mark.parametrize(
    ("code", "expected"), [("uz-Latn", "uz"), ("RU", "ru"), ("de", "uz"), (None, "uz")]
)
async def test_language_mapping(code: str | None, expected: str) -> None:
    user = await RegisterUser(FakeUnitOfWork(FakeDatabase()))(profile(language_code=code))
    assert user.language == expected


async def test_returning_user_profile_is_synced_but_language_kept() -> None:
    db = FakeDatabase()
    register = RegisterUser(FakeUnitOfWork(db))
    first = await register(profile())
    commits = db.commits
    again = await register(profile(language_code="uz"))  # Telegram app language changed
    assert again.id == first.id
    assert again.language == "ru"  # the user's explicit choice is not overridden
    assert db.commits == commits  # nothing changed, nothing written
    renamed = await register(profile(first_name="Vali", username=None))
    assert (renamed.first_name, renamed.username) == ("Vali", None)


async def test_blank_names_and_long_values_are_normalised() -> None:
    user = await RegisterUser(FakeUnitOfWork(FakeDatabase()))(
        profile(first_name="   ", username="u" * 100)
    )
    assert user.first_name == "-"
    assert user.username == "u" * 64


async def test_account_summary_and_bots_for_new_user() -> None:
    db = FakeDatabase()
    user = db.add_user()
    assert user.id
    summary = await GetAccountSummary(FakeUnitOfWork(db))(user.id)
    assert summary.balance.is_zero
    assert summary.recent == []
    assert await ListMyBots(FakeUnitOfWork(db))(user.id) == []


async def test_set_language() -> None:
    db = FakeDatabase()
    user = db.add_user()
    assert user.id
    await SetLanguage(FakeUnitOfWork(db))(user.id, "ru")
    assert db.state.users[user.id].language == "ru"
    with pytest.raises(ValidationError):
        await SetLanguage(FakeUnitOfWork(db))(user.id, "klingon")
    with pytest.raises(NotFoundError):
        await SetLanguage(FakeUnitOfWork(db))(UserId(999), "ru")
