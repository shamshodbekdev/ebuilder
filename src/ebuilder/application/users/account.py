"""Read models and small commands for the platform bot's account screens."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ebuilder.domain.shared.errors import NotFoundError, ValidationError
from ebuilder.domain.users.entities import SUPPORTED_LANGUAGES

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.billing.entities import LedgerEntry
    from ebuilder.domain.bots.entities import BotId, BotStatus
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import UserId


@dataclass(frozen=True, slots=True)
class AccountSummary:
    balance: Money
    recent: Sequence[LedgerEntry]


class GetAccountSummary:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, user_id: UserId, *, recent: int = 5) -> AccountSummary:
        async with self._uow as uow:
            balance = await uow.ledger.balance(user_id)
            history = await uow.ledger.history(user_id, limit=recent)
        return AccountSummary(balance=balance.amount, recent=history)


@dataclass(frozen=True, slots=True)
class BotSummary:
    bot_id: BotId
    username: str
    template_code: str
    status: BotStatus
    paid_until: datetime


class ListMyBots:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, owner_id: UserId) -> Sequence[BotSummary]:
        async with self._uow as uow:
            bots = await uow.bots.list_by_owner(owner_id)
        return [
            BotSummary(b.id, b.username, b.template_code, b.status, b.paid_until)
            for b in bots
            if b.status.value != "pending"
        ]


class SetLanguage:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, user_id: UserId, language: str) -> None:
        if language not in SUPPORTED_LANGUAGES:
            raise ValidationError(f"unsupported language {language!r}")
        async with self._uow as uow:
            user = await uow.users.get(user_id)
            if user is None:
                raise NotFoundError("user not found")
            user.language = language
            await uow.users.save(user)
            await uow.commit()
