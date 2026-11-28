"""Paid movies: the owner's own Checkout.uz shop, purchases and their confirmation.

Buyers pay the bot owner's shop directly; eBuilder only creates the invoice with the owner's
API key and checks its status. Purchases follow the same rules as platform deposits:

* the amount is copied from the movie when the purchase starts, never taken from the client;
* confirmation trusts nothing from the webhook request: the status and amount are fetched
  from Checkout.uz with the owner's key, and the purchase row is locked while settling, so
  any number of webhook calls or "check payment" taps issue exactly one access code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import uuid4

import structlog

from ebuilder.application.ports.crypto import TokenDecryptionError
from ebuilder.application.ports.movies import DuplicatePendingPurchaseError
from ebuilder.application.ports.payments import PaymentGatewayError, ProviderPaymentStatus
from ebuilder.domain.billing.entities import DepositId
from ebuilder.domain.tenants.movies import (
    AccessCode,
    CodeSource,
    MovieAlreadyOwnedError,
    MovieIsFreeError,
    MovieNotFoundError,
    MoviePurchase,
    PaymentAccount,
    PaymentsNotConfiguredError,
    PaymentsUnavailableError,
    PurchaseId,
    PurchaseStatus,
)

if TYPE_CHECKING:
    from structlog.typing import FilteringBoundLogger as BoundLogger

    from ebuilder.application.payments.webhook_urls import MoviePurchaseWebhookUrls
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.crypto import TokenCipher
    from ebuilder.application.ports.movies import AccessCodeVault, CheckoutGatewayFactory
    from ebuilder.application.ports.payments import CheckoutGateway, ProviderPayment
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.tenants.movies import MovieId

log = structlog.get_logger(__name__)

# A pending purchase is only given up this long after its invoice expired, so a payment made
# in the last seconds (or with clock skew against Checkout.uz) is never thrown away.
EXPIRY_GRACE = timedelta(minutes=5)
# A pending purchase without an invoice is still being created for this long (the Checkout
# call times out well before), and only then counts as a crashed attempt.
INVOICE_CREATION_TIMEOUT = timedelta(minutes=2)


class _Merchant:
    """The owner's Checkout.uz client, built from their decrypted key."""

    def __init__(self, cipher: TokenCipher, merchants: CheckoutGatewayFactory) -> None:
        self._cipher = cipher
        self._merchants = merchants

    def gateway(self, account: PaymentAccount, *, return_url: str | None) -> CheckoutGateway:
        try:
            key = self._cipher.decrypt(account.api_key_ciphertext)
        except TokenDecryptionError:
            log.error("movie.checkout_key_undecryptable", bot_id=str(account.bot_id))
            raise PaymentsUnavailableError from None
        return self._merchants.for_merchant(key, return_url=return_url)


@dataclass(frozen=True, slots=True)
class StartPurchaseCommand:
    bot_id: BotId
    buyer_telegram_id: int
    movie_id: MovieId
    bot_username: str  # the buyer returns to t.me/<bot> after paying


@dataclass(frozen=True, slots=True)
class PurchaseInvoice:
    purchase_id: PurchaseId
    pay_url: str
    amount: Money
    title: str


class StartMoviePurchase:
    """Create (or reuse) the buyer's invoice for a paid movie."""

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        cipher: TokenCipher,
        merchants: CheckoutGatewayFactory,
        urls: MoviePurchaseWebhookUrls,
        ttl: timedelta,
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._merchant = _Merchant(cipher, merchants)
        self._urls = urls
        self._ttl = ttl

    async def __call__(self, cmd: StartPurchaseCommand) -> PurchaseInvoice:
        now = self._clock.now()
        async with self._uow as uow:
            movie = await uow.movies.get(cmd.bot_id, cmd.movie_id)
            if movie is None or not movie.is_available:
                raise MovieNotFoundError
            if movie.price is None:
                raise MovieIsFreeError(movie)
            if await uow.access_codes.has_redeemed(cmd.bot_id, cmd.movie_id, cmd.buyer_telegram_id):
                raise MovieAlreadyOwnedError(movie)
            account = await uow.payment_accounts.get(cmd.bot_id)
            if account is None:
                raise PaymentsNotConfiguredError
            reusable = await self._reusable(uow, cmd)
            if reusable is not None:
                return PurchaseInvoice(reusable[0], reusable[1], reusable[2], movie.title)
            purchase = MoviePurchase(
                id=PurchaseId(uuid4()),
                bot_id=cmd.bot_id,
                movie_id=cmd.movie_id,
                buyer_telegram_id=cmd.buyer_telegram_id,
                amount=movie.price,
                expires_at=now + self._ttl,
                created_at=now,
            )
            try:
                await uow.movie_purchases.add(purchase)
            except DuplicatePendingPurchaseError:
                raise PaymentsUnavailableError from None  # a parallel tap is creating it
            await uow.commit()

        gateway = self._merchant.gateway(account, return_url=f"https://t.me/{cmd.bot_username}")
        try:
            invoice = await gateway.create_invoice(
                deposit_id=DepositId(purchase.id),  # used as the idempotency key only
                amount=purchase.amount,
                description=movie.title[:100],
                webhook_url=self._urls.for_purchase(purchase.id),
                expire_seconds=int(self._ttl.total_seconds()),
            )
        except PaymentGatewayError:
            log.warning("movie.invoice_failed", bot_id=str(cmd.bot_id))
            await self._settle(purchase.id, failed=True)
            raise PaymentsUnavailableError from None
        await self._settle(purchase.id, invoice=(invoice.external_id, invoice.pay_url))
        log.info("movie.purchase_started", bot_id=str(cmd.bot_id), purchase_id=str(purchase.id))
        return PurchaseInvoice(purchase.id, invoice.pay_url, purchase.amount, movie.title)

    async def _reusable(
        self, uow: UnitOfWork, cmd: StartPurchaseCommand
    ) -> tuple[PurchaseId, str, Money] | None:
        """The buyer's open invoice, if any. A stale pending purchase is closed instead."""
        pending = await uow.movie_purchases.pending_for(
            cmd.bot_id, cmd.buyer_telegram_id, cmd.movie_id
        )
        if pending is None:
            return None
        current = self._clock.now()
        if pending.pay_url is None:
            created = pending.created_at or current
            if current < created + INVOICE_CREATION_TIMEOUT:
                raise PaymentsUnavailableError  # another tap is creating the invoice right now
            pending.mark_failed()  # the invoice was never attached: that attempt crashed
        elif pending.is_open(current):
            return pending.id, pending.pay_url, pending.amount
        elif current < pending.expires_at + EXPIRY_GRACE:
            raise PaymentsUnavailableError  # just expired; may still be settling
        else:
            pending.mark_expired()
        await uow.movie_purchases.save(pending)
        return None

    async def _settle(
        self,
        purchase_id: PurchaseId,
        *,
        failed: bool = False,
        invoice: tuple[str, str] | None = None,
    ) -> None:
        async with self._uow as uow:
            purchase = await uow.movie_purchases.get(purchase_id, for_update=True)
            assert purchase is not None
            if purchase.status is not PurchaseStatus.PENDING:  # pragma: no cover - defensive
                log.error("movie.purchase_closed_while_invoicing", purchase_id=str(purchase_id))
                raise PaymentsUnavailableError
            if failed:
                purchase.mark_failed()
            elif invoice is not None:
                purchase.attach_invoice(*invoice)
            await uow.movie_purchases.save(purchase)
            await uow.commit()


class ConfirmationOutcome(StrEnum):
    PAID_NOW = "paid_now"  # this call issued the access code
    ALREADY_PAID = "already_paid"
    STILL_PENDING = "still_pending"
    CANCELED = "canceled"
    NOT_READY = "not_ready"  # the invoice is not attached yet
    UNKNOWN = "unknown"  # no such purchase (or not the requester's)
    REJECTED = "rejected"  # provider data contradicts our record; needs a human


@dataclass(frozen=True, slots=True)
class PurchaseConfirmation:
    outcome: ConfirmationOutcome
    purchase: MoviePurchase | None = None
    title: str = ""
    code: str | None = field(default=None, repr=False)  # canonical; set once paid
    buyer_language: str = "uz"
    bot_token: str | None = field(default=None, repr=False)  # set on PAID_NOW, to notify


class ConfirmMoviePurchase:
    """Settle a purchase from the owner's Checkout.uz shop and issue the access code.

    ``requester`` is the Telegram user asking from the bot ("check payment"); only the buyer
    gets an answer. The webhook passes None. Raises ``PaymentsUnavailableError`` when Checkout
    cannot be asked right now, so the caller can retry.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        cipher: TokenCipher,
        merchants: CheckoutGatewayFactory,
        vault: AccessCodeVault,
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._cipher = cipher
        self._merchant = _Merchant(cipher, merchants)
        self._vault = vault

    async def __call__(
        self, purchase_id: PurchaseId, *, requester: int | None = None
    ) -> PurchaseConfirmation:
        async with self._uow as uow:
            purchase = await uow.movie_purchases.get(purchase_id)
            if purchase is None or requester not in (None, purchase.buyer_telegram_id):
                return PurchaseConfirmation(ConfirmationOutcome.UNKNOWN)
            if purchase.status is PurchaseStatus.PAID:
                return await self._already_paid(uow, purchase)
            if purchase.status is not PurchaseStatus.PENDING:
                return PurchaseConfirmation(ConfirmationOutcome.CANCELED, purchase)
            if purchase.external_id is None:
                return PurchaseConfirmation(ConfirmationOutcome.NOT_READY, purchase)
            account = await uow.payment_accounts.get(purchase.bot_id)
        if account is None:
            log.warning("movie.confirm_without_account", purchase_id=str(purchase_id))
            raise PaymentsUnavailableError

        # Network call outside any transaction: no lock is held while waiting on Checkout.
        try:
            payment = await self._merchant.gateway(account, return_url=None).get_payment(
                purchase.external_id
            )
        except PaymentGatewayError:
            raise PaymentsUnavailableError from None
        bound = log.bind(purchase_id=str(purchase_id), bot_id=str(purchase.bot_id))
        if payment.external_id != purchase.external_id:
            bound.error("movie.payment_id_mismatch")
            return PurchaseConfirmation(ConfirmationOutcome.REJECTED, purchase)

        return await self._apply(purchase_id, payment, bound)

    async def _apply(
        self, purchase_id: PurchaseId, payment: ProviderPayment, bound: BoundLogger
    ) -> PurchaseConfirmation:
        """Apply Checkout's verdict under a row lock (re-checking what may have changed)."""
        async with self._uow as uow:
            locked = await uow.movie_purchases.get(purchase_id, for_update=True)
            assert locked is not None
            if locked.status is PurchaseStatus.PAID:
                return await self._already_paid(uow, locked)
            if locked.status is not PurchaseStatus.PENDING:
                return PurchaseConfirmation(ConfirmationOutcome.CANCELED, locked)
            match payment.status:
                case ProviderPaymentStatus.PAID:
                    if payment.amount != locked.amount:
                        bound.critical(
                            "movie.amount_mismatch",
                            expected_tiyin=locked.amount.tiyin,
                            reported_tiyin=payment.amount.tiyin,
                        )
                        return PurchaseConfirmation(ConfirmationOutcome.REJECTED, locked)
                    return await self._issue(uow, locked)
                case ProviderPaymentStatus.CANCELED | ProviderPaymentStatus.REVERSED:
                    locked.mark_failed()
                    await uow.movie_purchases.save(locked)
                    await uow.commit()
                    return PurchaseConfirmation(ConfirmationOutcome.CANCELED, locked)
                case ProviderPaymentStatus.PENDING:
                    return PurchaseConfirmation(ConfirmationOutcome.STILL_PENDING, locked)

    async def _issue(self, uow: UnitOfWork, purchase: MoviePurchase) -> PurchaseConfirmation:
        fresh = self._vault.new_code()
        [code] = await uow.access_codes.add_many(
            [
                AccessCode(
                    bot_id=purchase.bot_id,
                    movie_id=purchase.movie_id,
                    digest=fresh.digest,
                    ciphertext=fresh.ciphertext,
                    source=CodeSource.PURCHASE,
                    issued_to=purchase.buyer_telegram_id,
                )
            ]
        )
        assert code.id is not None
        purchase.mark_paid(self._clock.now(), code.id)
        await uow.movie_purchases.save(purchase)
        details = await self._details(uow, purchase)
        await uow.commit()
        log.info("movie.purchase_paid", bot_id=str(purchase.bot_id), purchase_id=str(purchase.id))
        return PurchaseConfirmation(
            ConfirmationOutcome.PAID_NOW,
            purchase,
            title=details[0],
            code=fresh.plaintext,
            buyer_language=details[1],
            bot_token=details[2],
        )

    async def _already_paid(self, uow: UnitOfWork, purchase: MoviePurchase) -> PurchaseConfirmation:
        code = (
            await uow.access_codes.get(purchase.access_code_id)
            if purchase.access_code_id is not None
            else None
        )
        title, language, _ = await self._details(uow, purchase)
        return PurchaseConfirmation(
            ConfirmationOutcome.ALREADY_PAID,
            purchase,
            title=title,
            code=self._vault.reveal(code.ciphertext) if code else None,
            buyer_language=language,
        )

    async def _details(
        self, uow: UnitOfWork, purchase: MoviePurchase
    ) -> tuple[str, str, str | None]:
        """Movie title, buyer language and the bot's token (to notify the buyer)."""
        movie = await uow.movies.get(purchase.bot_id, purchase.movie_id)
        member = await uow.members.get(purchase.bot_id, purchase.buyer_telegram_id)
        bot = await uow.bots.get(purchase.bot_id)
        token = None
        if bot is not None:
            try:
                token = self._cipher.decrypt(bot.token_ciphertext)
            except TokenDecryptionError:
                log.error("tenant.token_undecryptable", bot_id=str(purchase.bot_id))
        return (
            movie.title if movie else "",
            member.language if member else "uz",
            token,
        )
