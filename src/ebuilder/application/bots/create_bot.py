from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import structlog

from ebuilder.application.bots.webhooks import new_webhook_id
from ebuilder.application.ports.repositories import DuplicateBotError
from ebuilder.application.ports.telegram import TelegramApiError
from ebuilder.domain.billing.entities import EntryKind, InsufficientFundsError, LedgerEntry
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.errors import DomainError, NotFoundError

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.application.bots.webhooks import BotWebhooks
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.crypto import TokenCipher
    from ebuilder.application.ports.telegram import BotIdentity, TelegramBotApi
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.catalog import Catalog, Plan, Template
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import UserId

log = structlog.get_logger(__name__)

# A reservation older than this was abandoned by a crashed request and may be taken over.
ABANDONED_RESERVATION_AGE = timedelta(minutes=10)


class BotAlreadyRegisteredError(DomainError):
    code = "bot_already_registered"

    def __init__(self, *, owned_by_requester: bool) -> None:
        super().__init__(self.code)
        self.owned_by_requester = owned_by_requester


class BotProvisioningError(DomainError):
    """Telegram was unavailable or refused the webhook; nothing was charged."""

    code = "bot_provisioning_failed"


@dataclass(frozen=True, slots=True)
class CreateBotCommand:
    owner_id: UserId
    template_code: str
    plan_code: str
    token: str
    # Stable id of the user's request (e.g. "<chat_id>:<message_id>"). A retried request
    # with the same id can never be charged twice.
    request_id: str


@dataclass(frozen=True, slots=True)
class BotCreated:
    bot_id: BotId
    username: str
    paid_until: datetime
    price: Money
    balance_after: Money


class CreateBot:
    """Attach a user's Telegram bot to the platform and charge for the first period.

    A saga with a reservation, so that a failure at any step leaves nothing half-done and no
    network call happens inside a DB transaction:

    1. Resolve template, plan and price on the server, then call ``getMe`` to prove the token
       works and learn which bot it is.
    2. **Reserve**: commit the bot as ``pending``. The partial unique index on live bots lets
       exactly one concurrent request own a given Telegram bot, and only the owner of the
       reservation ever touches that bot's webhook. (Without this, a losing request's cleanup
       would delete the winner's webhook, since both use the same token.)
    3. ``setWebhook``. On failure the reservation is released and nothing is charged.
    4. **Charge and activate** in one transaction. On failure (e.g. the balance was spent
       concurrently) the webhook is removed and the reservation released.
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

    async def __call__(self, cmd: CreateBotCommand) -> BotCreated:
        template, plan, price = self._catalog.quote(cmd.template_code, cmd.plan_code)
        token = cmd.token.strip()
        try:
            identity = await self._telegram.get_me(token)
        except TelegramApiError as exc:  # transient; InvalidBotTokenError propagates as-is
            raise BotProvisioningError from exc
        bound = log.bind(
            owner_id=cmd.owner_id,
            telegram_bot_id=identity.id,
            template=template.code,
            token_fingerprint=self._cipher.fingerprint(token),
        )

        bot = await self._reserve(cmd.owner_id, identity, template, token, price)
        try:
            await self._telegram.set_webhook(
                token,
                url=self._webhooks.url(bot.webhook_id),
                secret_token=self._webhooks.secret(bot.webhook_id),
                allowed_updates=template.allowed_updates,
            )
        except TelegramApiError as exc:
            bound.warning("bot.webhook_registration_failed", error=str(exc))
            await self._release(bot.id)
            raise BotProvisioningError from exc

        try:
            balance_after = await self._charge_and_activate(bot.id, price, plan, cmd.request_id)
        except Exception:
            await self._undo_webhook(token, bound)
            await self._release(bot.id)
            raise

        bound.info("bot.created", bot_id=str(bot.id), plan=plan.code, price_tiyin=price.tiyin)
        return BotCreated(
            bot_id=bot.id,
            username=bot.username,
            paid_until=self._clock.now() + plan.period,
            price=price,
            balance_after=balance_after,
        )

    async def _reserve(
        self, owner_id: UserId, identity: BotIdentity, template: Template, token: str, price: Money
    ) -> Bot:
        now = self._clock.now()
        bot = Bot(
            id=BotId(uuid.uuid4()),
            owner_id=owner_id,
            telegram_bot_id=identity.id,
            username=identity.username,
            template_code=template.code,
            token_ciphertext=self._cipher.encrypt(token),
            token_fingerprint=self._cipher.fingerprint(token),
            webhook_id=new_webhook_id(),
            status=BotStatus.PENDING,
            paid_until=now,  # set for real on activation
        )
        async with self._uow as uow:
            user = await uow.users.get(owner_id)
            if user is None:
                raise NotFoundError("user not found")
            user.ensure_active()
            # Fail fast on the common case; the authoritative check is the atomic debit.
            if not (await uow.ledger.balance(owner_id)).can_afford(price):
                raise InsufficientFundsError

            existing = await uow.bots.get_live_by_telegram_id(identity.id)
            if existing is not None and self._is_abandoned(existing, now):
                existing.delete()
                await uow.bots.save(existing)
            elif existing is not None:
                raise BotAlreadyRegisteredError(owned_by_requester=existing.owner_id == owner_id)
            try:
                await uow.bots.add(bot)
            except DuplicateBotError as exc:  # lost a concurrent race for the same bot
                raise BotAlreadyRegisteredError(owned_by_requester=False) from exc
            await uow.commit()
        return bot

    async def _charge_and_activate(
        self, bot_id: BotId, price: Money, plan: Plan, request_id: str
    ) -> Money:
        async with self._uow as uow:
            bot = await uow.bots.get(bot_id)
            if bot is None or bot.status is not BotStatus.PENDING:
                raise BotProvisioningError("reservation lost")
            result = await uow.ledger.post(
                LedgerEntry.debit(
                    user_id=bot.owner_id,
                    amount=price,
                    kind=EntryKind.BOT_PURCHASE,
                    key=f"bot_purchase:{request_id}",
                    bot_id=bot.id,
                    description=f"@{bot.username} {bot.template_code} {plan.code}",
                )
            )
            if not result.applied:
                # This request id already paid for a bot: never charge twice.
                raise BotAlreadyRegisteredError(owned_by_requester=True)
            bot.activate(self._clock.now() + plan.period)
            await uow.bots.save(bot)
            await uow.commit()
        assert result.entry.balance_after is not None
        return result.entry.balance_after

    async def _release(self, bot_id: BotId) -> None:
        async with self._uow as uow:
            bot = await uow.bots.get(bot_id)
            if bot is not None and bot.status is BotStatus.PENDING:
                bot.delete()
                await uow.bots.save(bot)
                await uow.commit()

    async def _undo_webhook(self, token: str, bound: Any) -> None:
        # Best effort: a leftover webhook only means Telegram posts updates that our endpoint
        # rejects (unknown webhook id), so a failure here is logged, not raised.
        try:
            await self._telegram.delete_webhook(token, drop_pending_updates=True)
        except TelegramApiError:
            bound.warning("bot.webhook_rollback_failed")
        else:
            bound.info("bot.webhook_rolled_back")

    @staticmethod
    def _is_abandoned(bot: Bot, now: datetime) -> bool:
        return (
            bot.status is BotStatus.PENDING
            and bot.created_at is not None
            and now - bot.created_at > ABANDONED_RESERVATION_AGE
        )
