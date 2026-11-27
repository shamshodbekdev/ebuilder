from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.crypto import TokenDecryptionError

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.crypto import TokenCipher
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TenantBot:
    """Everything the tenant runtime needs to serve one bot's updates."""

    bot_id: BotId
    webhook_id: str
    template_code: str
    telegram_bot_id: int
    username: str
    owner_telegram_id: int
    token: str = field(repr=False)  # decrypted; never log this object's fields individually


class ResolveTenantBot:
    """Look up the bot behind a webhook id, or None if it must not be served.

    Bots that are pending, suspended, disabled, deleted or simply past ``paid_until`` are not
    served, even if the expiry job has not suspended them yet.
    """

    def __init__(self, uow: UnitOfWork, cipher: TokenCipher, clock: Clock) -> None:
        self._uow = uow
        self._cipher = cipher
        self._clock = clock

    async def __call__(self, webhook_id: str) -> TenantBot | None:
        async with self._uow as uow:
            bot = await uow.bots.get_by_webhook_id(webhook_id)
            if bot is None or not bot.should_receive_updates or not bot.is_paid(self._clock.now()):
                return None
            owner = await uow.users.get(bot.owner_id)
        if owner is None:  # pragma: no cover - FK guarantees the owner exists
            return None
        try:
            token = self._cipher.decrypt(bot.token_ciphertext)
        except TokenDecryptionError:
            log.error("tenant.token_undecryptable", bot_id=str(bot.id))
            return None
        return TenantBot(
            bot_id=bot.id,
            webhook_id=bot.webhook_id,
            template_code=bot.template_code,
            telegram_bot_id=bot.telegram_bot_id,
            username=bot.username,
            owner_telegram_id=owner.telegram_id,
            token=token,
        )
