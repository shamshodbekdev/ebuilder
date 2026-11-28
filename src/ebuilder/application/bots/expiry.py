from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.crypto import TokenDecryptionError
from ebuilder.application.ports.telegram import InvalidBotTokenError, TelegramApiError
from ebuilder.domain.notifications.entities import Notification

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.crypto import TokenCipher
    from ebuilder.application.ports.telegram import TelegramBotApi
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import Bot

log = structlog.get_logger(__name__)

# Bounded work per run; the job runs every minute, so a backlog clears quickly anyway.
MAX_BATCHES = 10


@dataclass(frozen=True, slots=True)
class SuspensionReport:
    suspended: int = 0
    webhooks_removed: int = 0


class SuspendExpiredBots:
    """Suspend active bots whose paid period has ended, and tell their owners.

    The status change and the owner's notification commit together. Removing the webhook
    happens afterwards and is best effort: the tenant runtime already refuses any bot that is
    not active and paid, so a bot stops answering the moment its period ends, even before
    this job runs. Removing the webhook just stops Telegram from sending updates nobody
    will handle. A renewal registers it again.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        telegram: TelegramBotApi,
        cipher: TokenCipher,
        clock: Clock,
        *,
        batch_size: int = 100,
    ) -> None:
        self._uow = uow
        self._telegram = telegram
        self._cipher = cipher
        self._clock = clock
        self._batch = batch_size

    async def __call__(self) -> SuspensionReport:
        suspended = removed = 0
        for _ in range(MAX_BATCHES):
            batch = await self._suspend_batch()
            suspended += len(batch)
            for bot in batch:
                removed += await self._remove_webhook(bot)
            if len(batch) < self._batch:
                break
        report = SuspensionReport(suspended=suspended, webhooks_removed=removed)
        if suspended:
            log.info("bots.suspended", suspended=suspended, webhooks_removed=removed)
        return report

    async def _suspend_batch(self) -> list[Bot]:
        now = self._clock.now()
        async with self._uow as uow:
            expired = await uow.bots.list_expired(now, limit=self._batch)
            changed = [bot for bot in expired if bot.suspend_if_expired(now)]
            for bot in changed:
                await uow.bots.save(bot)
                await uow.notifications.add(Notification.bot_suspended(bot, now))
                log.info(
                    "bot.suspended",
                    bot_id=str(bot.id),
                    owner_id=bot.owner_id,
                    paid_until=bot.paid_until.isoformat(),
                )
            await uow.commit()
        return changed

    async def _remove_webhook(self, bot: Bot) -> int:
        bound = log.bind(bot_id=str(bot.id), token_fingerprint=bot.token_fingerprint)
        try:
            token = self._cipher.decrypt(bot.token_ciphertext)
            await self._telegram.delete_webhook(token, drop_pending_updates=True)
        except TokenDecryptionError:
            bound.error("bot.suspend_token_undecryptable")
        except InvalidBotTokenError:
            # Revoked in @BotFather: Telegram already delivers nothing for this token.
            bound.info("bot.suspend_token_revoked")
        except TelegramApiError:
            bound.warning("bot.suspend_webhook_not_removed")
        else:
            return 1
        return 0
