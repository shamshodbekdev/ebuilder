from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ebuilder.application.ports.repositories import DuplicateBotError
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.users.entities import UserId
from ebuilder.infrastructure.db.models import BotModel

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession


_UNIQUE_CONSTRAINTS = ("uq_bots_telegram_bot_id_live", "uq_bots_webhook_id")


class SqlBotRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, bot_id: BotId) -> Bot | None:
        row = await self._session.get(BotModel, bot_id)
        return _to_entity(row) if row else None

    async def get_by_webhook_id(self, webhook_id: str) -> Bot | None:
        row = await self._session.scalar(select(BotModel).where(BotModel.webhook_id == webhook_id))
        return _to_entity(row) if row else None

    async def get_live_by_telegram_id(self, telegram_bot_id: int) -> Bot | None:
        row = await self._session.scalar(
            select(BotModel).where(
                BotModel.telegram_bot_id == telegram_bot_id,
                BotModel.status != BotStatus.DELETED.value,
            )
        )
        return _to_entity(row) if row else None

    async def list_by_owner(self, owner_id: UserId) -> Sequence[Bot]:
        rows = await self._session.scalars(
            select(BotModel)
            .where(BotModel.owner_id == owner_id, BotModel.status != BotStatus.DELETED.value)
            .order_by(BotModel.created_at.desc())
        )
        return [_to_entity(r) for r in rows]

    async def add(self, bot: Bot) -> None:
        row = BotModel(id=bot.id)
        _apply(bot, row)
        try:
            # Savepoint: the caller can recover (e.g. compensate) after a uniqueness conflict.
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            if any(name in str(exc.orig) for name in _UNIQUE_CONSTRAINTS):
                raise DuplicateBotError(str(exc.orig)) from exc
            raise
        await self._session.refresh(row, ["created_at"])
        bot.created_at = row.created_at

    async def save(self, bot: Bot) -> None:
        row = await self._session.get(BotModel, bot.id)
        if row is None:
            raise LookupError(f"bot {bot.id} does not exist")
        _apply(bot, row)
        await self._session.flush()


def _apply(bot: Bot, row: BotModel) -> None:
    row.owner_id = bot.owner_id
    row.telegram_bot_id = bot.telegram_bot_id
    row.username = bot.username
    row.template_code = bot.template_code
    row.token_ciphertext = bot.token_ciphertext
    row.token_fingerprint = bot.token_fingerprint
    row.webhook_id = bot.webhook_id
    row.status = bot.status.value
    row.paid_until = bot.paid_until


def _to_entity(row: BotModel) -> Bot:
    return Bot(
        id=BotId(row.id),
        owner_id=UserId(row.owner_id),
        telegram_bot_id=row.telegram_bot_id,
        username=row.username,
        template_code=row.template_code,
        token_ciphertext=row.token_ciphertext,
        token_fingerprint=row.token_fingerprint,
        webhook_id=row.webhook_id,
        status=BotStatus(row.status),
        paid_until=row.paid_until,
        created_at=row.created_at,
    )
