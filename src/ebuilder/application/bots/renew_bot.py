from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.bots.create_bot import BotProvisioningError
from ebuilder.application.ports.telegram import TelegramApiError
from ebuilder.domain.billing.entities import EntryKind, InsufficientFundsError, LedgerEntry
from ebuilder.domain.bots.entities import BotStatus
from ebuilder.domain.shared.errors import DomainError, NotFoundError

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.application.bots.webhooks import BotWebhooks
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.crypto import TokenCipher
    from ebuilder.application.ports.telegram import TelegramBotApi
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.catalog import Catalog, Plan, Template
    from ebuilder.domain.bots.entities import Bot, BotId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import UserId

log = structlog.get_logger(__name__)

_RENEWABLE = frozenset({BotStatus.ACTIVE, BotStatus.SUSPENDED, BotStatus.DISABLED})


class BotNotRenewableError(DomainError):
    """The bot is being provisioned or was deleted."""

    code = "bot_not_renewable"


class RenewalAlreadyAppliedError(DomainError):
    """This exact request (the same renewal button) was already paid for."""

    code = "renewal_already_applied"


@dataclass(frozen=True, slots=True)
class RenewBotCommand:
    owner_id: UserId
    bot_id: BotId
    plan_code: str
    # Stable id of the user's action (e.g. "<chat>:<message>:<plan>"): a repeated tap on the
    # same button is charged once.
    request_id: str


@dataclass(frozen=True, slots=True)
class BotRenewed:
    username: str
    paid_until: datetime
    price: Money
    balance_after: Money
    reactivated: bool  # the bot was suspended and is serving updates again


class RenewBot:
    """Extend a bot's subscription from the owner's balance, reviving it if suspended.

    The price comes from the catalog, never from the client. Paid time left is kept: the
    new period starts at ``paid_until`` if that is still ahead, otherwise now.

    For a suspended bot this is a saga like ``CreateBot``, with no network call inside a
    transaction. The webhook is registered first, so a Telegram failure charges nothing.
    The charge and the extension then commit together. If the charge fails (balance spent
    meanwhile), the webhook is removed again, unless a concurrent renewal has already
    revived the bot.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        telegram: TelegramBotApi,
        cipher: TokenCipher,
        webhooks: BotWebhooks,
        catalog: Catalog,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._telegram = telegram
        self._cipher = cipher
        self._webhooks = webhooks
        self._catalog = catalog
        self._clock = clock

    async def __call__(self, cmd: RenewBotCommand) -> BotRenewed:
        bot = await self._precheck(cmd)
        template, plan, price = self._catalog.quote(bot.template_code, cmd.plan_code)
        bound = log.bind(bot_id=str(bot.id), owner_id=cmd.owner_id, plan=plan.code)

        token = None
        if bot.status is BotStatus.SUSPENDED:
            token = self._cipher.decrypt(bot.token_ciphertext)
            await self._register_webhook(bot, template, token, bound)
        try:
            renewed = await self._charge_and_extend(cmd, plan, price)
        except Exception:
            if token is not None:
                await self._undo_webhook(bot.id, token, bound)
            raise
        bound.info(
            "bot.renewed",
            price_tiyin=price.tiyin,
            paid_until=renewed.paid_until.isoformat(),
            reactivated=renewed.reactivated,
        )
        return renewed

    async def _precheck(self, cmd: RenewBotCommand) -> Bot:
        """Fail fast without side effects; the transaction re-checks everything under lock."""
        async with self._uow as uow:
            user = await uow.users.get(cmd.owner_id)
            if user is None:
                raise NotFoundError("user not found")
            user.ensure_active()
            bot = await self._owned(uow, cmd)
            _, _, price = self._catalog.quote(bot.template_code, cmd.plan_code)
            if not (await uow.ledger.balance(cmd.owner_id)).can_afford(price):
                raise InsufficientFundsError
        return bot

    async def _charge_and_extend(
        self, cmd: RenewBotCommand, plan: Plan, price: Money
    ) -> BotRenewed:
        now = self._clock.now()
        async with self._uow as uow:
            bot = await self._owned(uow, cmd, for_update=True)
            was_suspended = bot.status is BotStatus.SUSPENDED
            result = await uow.ledger.post(
                LedgerEntry.debit(
                    user_id=bot.owner_id,
                    amount=price,
                    kind=EntryKind.BOT_RENEWAL,
                    key=f"bot_renewal:{cmd.request_id}",
                    bot_id=bot.id,
                    description=f"@{bot.username} {bot.template_code} {plan.code}",
                )
            )
            if not result.applied:
                raise RenewalAlreadyAppliedError
            bot.extend(plan.period, now)
            await uow.bots.save(bot)
            await uow.commit()
        assert result.entry.balance_after is not None
        return BotRenewed(
            username=bot.username,
            paid_until=bot.paid_until,
            price=price,
            balance_after=result.entry.balance_after,
            reactivated=was_suspended and bot.status is BotStatus.ACTIVE,
        )

    @staticmethod
    async def _owned(uow: UnitOfWork, cmd: RenewBotCommand, *, for_update: bool = False) -> Bot:
        bot = await uow.bots.get(cmd.bot_id, for_update=for_update)
        # Someone else's bot looks exactly like a missing one.
        if bot is None or bot.owner_id != cmd.owner_id:
            raise NotFoundError("bot not found")
        if bot.status not in _RENEWABLE:
            raise BotNotRenewableError
        return bot

    async def _register_webhook(
        self, bot: Bot, template: Template, token: str, bound: structlog.typing.FilteringBoundLogger
    ) -> None:
        try:
            await self._telegram.set_webhook(
                token,
                url=self._webhooks.url(bot.webhook_id),
                secret_token=self._webhooks.secret(bot.webhook_id),
                allowed_updates=template.allowed_updates,
            )
        except TelegramApiError as exc:  # InvalidBotTokenError (revoked) propagates as-is
            bound.warning("bot.renewal_webhook_failed", error=type(exc).__name__)
            raise BotProvisioningError from exc

    async def _undo_webhook(
        self, bot_id: BotId, token: str, bound: structlog.typing.FilteringBoundLogger
    ) -> None:
        async with self._uow as uow:
            bot = await uow.bots.get(bot_id)
        if bot is not None and bot.status is BotStatus.ACTIVE:
            return  # revived by a concurrent renewal: its webhook must stay
        try:
            await self._telegram.delete_webhook(token, drop_pending_updates=True)
        except TelegramApiError:
            bound.warning("bot.renewal_webhook_rollback_failed")
