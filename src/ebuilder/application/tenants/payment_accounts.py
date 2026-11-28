"""A bot owner's own Checkout.uz shop, used by templates that sell to end users (kino)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.tenants.movies import PaymentAccount

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.crypto import TokenCipher
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId

log = structlog.get_logger(__name__)


class SetCheckoutKey:
    """Connect (or, with None, disconnect) the owner's Checkout.uz shop. The key is encrypted
    at rest and only ever shown back as a fingerprint."""

    def __init__(self, uow: UnitOfWork, cipher: TokenCipher, clock: Clock) -> None:
        self._uow = uow
        self._cipher = cipher
        self._clock = clock

    async def __call__(self, bot_id: BotId, api_key: str | None) -> PaymentAccount | None:
        async with self._uow as uow:
            if api_key is None:
                await uow.payment_accounts.delete(bot_id)
                await uow.commit()
                log.info("movie.checkout_disconnected", bot_id=str(bot_id))
                return None
            key = api_key.strip()
            if not 8 <= len(key) <= 256 or any(c.isspace() for c in key):
                raise ValidationError("malformed API key")
            account = PaymentAccount(
                bot_id=bot_id,
                api_key_ciphertext=self._cipher.encrypt(key),
                key_fingerprint=self._cipher.fingerprint(key),
                updated_at=self._clock.now(),
            )
            await uow.payment_accounts.put(account)
            await uow.commit()
        log.info("movie.checkout_connected", bot_id=str(bot_id), key=account.key_fingerprint)
        return account


class GetPaymentAccount:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId) -> PaymentAccount | None:
        async with self._uow as uow:
            return await uow.payment_accounts.get(bot_id)
