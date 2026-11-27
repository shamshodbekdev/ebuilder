from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.repositories import DuplicateUserError
from ebuilder.domain.users.entities import (
    DEFAULT_LANGUAGE,
    SUPPORTED_LANGUAGES,
    TelegramUserId,
    User,
)

if TYPE_CHECKING:
    from ebuilder.application.ports.uow import UnitOfWork

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TelegramProfile:
    telegram_id: int
    first_name: str
    username: str | None
    language_code: str | None


class RegisterUser:
    """Get the platform user for a Telegram account, creating it on first contact.

    Runs on every platform-bot update, so it writes only when something changed. Concurrent
    first contacts (e.g. a double-tapped /start) are resolved by the unique Telegram id: the
    loser re-reads the winner's row.
    """

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, profile: TelegramProfile) -> User:
        telegram_id = TelegramUserId(profile.telegram_id)
        first_name = (profile.first_name or "").strip()[:128] or "-"
        username = profile.username[:64] if profile.username else None
        async with self._uow as uow:
            user = await uow.users.get_by_telegram_id(telegram_id)
            if user is not None:
                if user.update_profile(first_name=first_name, username=username):
                    await uow.users.save(user)
                    await uow.commit()
                return user
            new = User(
                telegram_id=telegram_id,
                first_name=first_name,
                username=username,
                language=_language(profile.language_code),
            )
            try:
                created = await uow.users.add(new)
            except DuplicateUserError:
                existing = await uow.users.get_by_telegram_id(telegram_id)
                assert existing is not None
                return existing
            await uow.commit()
        log.info("user.registered", user_id=created.id, language=created.language)
        return created


def _language(code: str | None) -> str:
    # Telegram sends IETF tags such as "ru" or "uz-Latn".
    base = (code or "").split("-")[0].lower()
    return base if base in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
