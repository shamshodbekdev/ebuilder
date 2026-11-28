"""Dependency-injection composition root.

This is the only module that names concrete infrastructure classes. Each process (API, worker,
HUMO listener) builds its container from the providers it needs, so a process never initialises
resources it does not use.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
from aiogram.fsm.storage.base import BaseStorage, DefaultKeyBuilder
from aiogram.fsm.storage.redis import RedisStorage
from dishka import AsyncContainer, Provider, Scope, from_context, make_async_container, provide
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ebuilder import __version__
from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.application.bots.create_bot import CreateBot
from ebuilder.application.bots.expiry import SuspendExpiredBots
from ebuilder.application.bots.renew_bot import RenewBot
from ebuilder.application.bots.resolve_tenant import ResolveTenantBot
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.application.notifications.daily_summary import QueueDailySummary
from ebuilder.application.notifications.deliver import DeliverNotifications
from ebuilder.application.payments.confirm_checkout_deposit import ConfirmCheckoutDeposit
from ebuilder.application.payments.create_checkout_deposit import CreateCheckoutDeposit
from ebuilder.application.payments.create_humo_deposit import CreateHumoDeposit, HumoTransferTarget
from ebuilder.application.payments.maintenance import (
    ExpireStaleDeposits,
    ReconcileCheckoutDeposits,
)
from ebuilder.application.payments.match_humo_payment import MatchHumoPayment
from ebuilder.application.payments.webhook_urls import (
    CheckoutWebhookUrls,
    MoviePurchaseWebhookUrls,
    WebhookTokenSigner,
)
from ebuilder.application.ports.clock import Clock
from ebuilder.application.ports.crypto import TokenCipher
from ebuilder.application.ports.movies import AccessCodeVault, CheckoutGatewayFactory
from ebuilder.application.ports.notifications import NotificationRenderer
from ebuilder.application.ports.payments import CheckoutGateway
from ebuilder.application.ports.telegram import TelegramBotApi
from ebuilder.application.ports.uow import UnitOfWork
from ebuilder.application.tenants.feedback import (
    AcceptFeedback,
    FindFeedbackByOwnerMessage,
    GetFeedbackOverview,
    MarkFeedbackAnswered,
    RecordFeedbackDelivery,
)
from ebuilder.application.tenants.members import JoinBot, SetMemberBlocked
from ebuilder.application.tenants.movie_purchases import (
    ConfirmMoviePurchase,
    StartMoviePurchase,
)
from ebuilder.application.tenants.movies import (
    AddMovie,
    DeleteMovie,
    GenerateAccessCodes,
    GetMovieCard,
    GetMovieStats,
    ListMovies,
    OpenMovie,
    RedeemAccessCode,
    RevokeUnusedCodes,
    SetMoviePrice,
)
from ebuilder.application.tenants.payment_accounts import GetPaymentAccount, SetCheckoutKey
from ebuilder.application.tenants.referral import (
    GetAudienceStats,
    GetInvitedCount,
    GetLeaderboard,
)
from ebuilder.application.users.account import GetAccountSummary, ListMyBots, SetLanguage
from ebuilder.application.users.register_user import RegisterUser
from ebuilder.config import CheckoutSettings, HumoSettings, Settings
from ebuilder.domain.bots.catalog import Catalog
from ebuilder.domain.tenants.feedback import FeedbackPolicy
from ebuilder.domain.users.entities import TelegramUserId
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.engine import create_engine, create_session_factory
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from ebuilder.infrastructure.payments.checkout_uz import (
    DEFAULT_BASE_URL,
    CheckoutUzClient,
    CheckoutUzMerchants,
)
from ebuilder.infrastructure.security.access_codes import HmacAccessCodeVault
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from ebuilder.infrastructure.telegram.bot_api import TelegramHttpBotApi
from ebuilder.presentation.telegram.platform.notifications import PlatformNotificationRenderer

# How long a movie invoice stays payable.
PURCHASE_TTL = timedelta(hours=1)

# How long a pending deposit stays matchable after its expiry when HUMO is not configured.
DEFAULT_DEPOSIT_GRACE = timedelta(minutes=30)


class ConfigProvider(Provider):
    """Exposes the immutable ``Settings`` passed in when the container is created."""

    settings = from_context(provides=Settings, scope=Scope.APP)


class InfrastructureProvider(Provider):
    clock = provide(SystemClock, scope=Scope.APP, provides=Clock)

    @provide(scope=Scope.APP)
    async def http_client(self) -> AsyncIterator[httpx.AsyncClient]:
        """One pooled client per process; adapters set their own per-call timeouts."""
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0),
            headers={"User-Agent": f"ebuilder/{__version__}"},
            follow_redirects=False,
        ) as client:
            yield client


class SecurityProvider(Provider):
    @provide(scope=Scope.APP)
    def token_cipher(self, settings: Settings) -> TokenCipher:
        current, retired = settings.security.encryption_keys()
        return AesGcmTokenCipher(current, retired)


class RedisProvider(Provider):
    @provide(scope=Scope.APP)
    async def redis(self, settings: Settings) -> AsyncIterator[Redis]:
        client = Redis.from_url(
            settings.redis.url.get_secret_value(), socket_timeout=5, health_check_interval=30
        )
        yield client
        await client.aclose()

    @provide(scope=Scope.APP)
    def fsm_storage(self, redis: Redis) -> BaseStorage:
        # with_bot_id=True is essential: every tenant bot shares this storage, and without the
        # bot id in the key one user's conversation state would leak between different bots.
        return RedisStorage(
            redis,
            key_builder=DefaultKeyBuilder(prefix="fsm", with_bot_id=True),
            state_ttl=86_400,
            data_ttl=86_400,
        )


class TelegramProvider(Provider):
    @provide(scope=Scope.APP)
    def bot_api(self, settings: Settings, http: httpx.AsyncClient) -> TelegramBotApi:
        return TelegramHttpBotApi(http, base_url=str(settings.telegram.api_base_url))

    @provide(scope=Scope.APP)
    def bot_webhooks(self, settings: Settings) -> BotWebhooks:
        return BotWebhooks(
            str(settings.app.public_url),
            settings.telegram.tenant_webhook_key.get_secret_value().encode(),
        )


class UsersProvider(Provider):
    @provide(scope=Scope.REQUEST)
    def register(self, uow: UnitOfWork) -> RegisterUser:
        return RegisterUser(uow)

    @provide(scope=Scope.REQUEST)
    def summary(self, uow: UnitOfWork) -> GetAccountSummary:
        return GetAccountSummary(uow)

    @provide(scope=Scope.REQUEST)
    def list_bots(self, uow: UnitOfWork) -> ListMyBots:
        return ListMyBots(uow)

    @provide(scope=Scope.REQUEST)
    def set_language(self, uow: UnitOfWork) -> SetLanguage:
        return SetLanguage(uow)


class TenantsProvider(Provider):
    """Use cases behind tenant bot templates."""

    @provide(scope=Scope.REQUEST)
    def join(self, uow: UnitOfWork, clock: Clock) -> JoinBot:
        return JoinBot(uow, clock)

    @provide(scope=Scope.REQUEST)
    def invited(self, uow: UnitOfWork) -> GetInvitedCount:
        return GetInvitedCount(uow)

    @provide(scope=Scope.REQUEST)
    def leaderboard(self, uow: UnitOfWork) -> GetLeaderboard:
        return GetLeaderboard(uow)

    @provide(scope=Scope.REQUEST)
    def audience(self, uow: UnitOfWork, clock: Clock) -> GetAudienceStats:
        return GetAudienceStats(uow, clock)

    @provide(scope=Scope.REQUEST)
    def set_blocked(self, uow: UnitOfWork, clock: Clock) -> SetMemberBlocked:
        return SetMemberBlocked(uow, clock)

    @provide(scope=Scope.APP)
    def feedback_policy(self) -> FeedbackPolicy:
        return FeedbackPolicy()

    @provide(scope=Scope.REQUEST)
    def accept_feedback(
        self, uow: UnitOfWork, clock: Clock, policy: FeedbackPolicy
    ) -> AcceptFeedback:
        return AcceptFeedback(uow, clock, policy)

    @provide(scope=Scope.REQUEST)
    def record_delivery(self, uow: UnitOfWork) -> RecordFeedbackDelivery:
        return RecordFeedbackDelivery(uow)

    @provide(scope=Scope.REQUEST)
    def find_feedback(self, uow: UnitOfWork) -> FindFeedbackByOwnerMessage:
        return FindFeedbackByOwnerMessage(uow)

    @provide(scope=Scope.REQUEST)
    def mark_answered(self, uow: UnitOfWork, clock: Clock) -> MarkFeedbackAnswered:
        return MarkFeedbackAnswered(uow, clock)

    @provide(scope=Scope.REQUEST)
    def feedback_overview(self, uow: UnitOfWork, clock: Clock) -> GetFeedbackOverview:
        return GetFeedbackOverview(uow, clock)


class MoviesProvider(Provider):
    """The movie-code template. Purchases are paid into bot owners' own Checkout.uz shops, so
    this works whether or not eBuilder's own Checkout account is configured."""

    @provide(scope=Scope.APP)
    def vault(self, settings: Settings, cipher: TokenCipher) -> AccessCodeVault:
        key = settings.security.access_code_key.get_secret_value().encode()
        return HmacAccessCodeVault(key, cipher)

    @provide(scope=Scope.APP)
    def merchants(self, settings: Settings, http: httpx.AsyncClient) -> CheckoutGatewayFactory:
        base = str(settings.checkout.base_url) if settings.checkout else DEFAULT_BASE_URL
        return CheckoutUzMerchants(http, base_url=base)

    @provide(scope=Scope.APP)
    def purchase_urls(self, settings: Settings) -> MoviePurchaseWebhookUrls:
        # A key of its own, derived so that no new secret has to be configured.
        master = settings.telegram.tenant_webhook_key.get_secret_value().encode()
        key = hmac.new(master, b"movie-purchase-webhooks", hashlib.sha256).digest()
        signer = WebhookTokenSigner(key, purpose="movie")
        return MoviePurchaseWebhookUrls(str(settings.app.public_url), signer)

    @provide(scope=Scope.REQUEST)
    def add(self, uow: UnitOfWork, clock: Clock) -> AddMovie:
        return AddMovie(uow, clock)

    @provide(scope=Scope.REQUEST)
    def list_movies(self, uow: UnitOfWork) -> ListMovies:
        return ListMovies(uow)

    @provide(scope=Scope.REQUEST)
    def card(self, uow: UnitOfWork) -> GetMovieCard:
        return GetMovieCard(uow)

    @provide(scope=Scope.REQUEST)
    def set_price(self, uow: UnitOfWork) -> SetMoviePrice:
        return SetMoviePrice(uow)

    @provide(scope=Scope.REQUEST)
    def delete(self, uow: UnitOfWork, clock: Clock) -> DeleteMovie:
        return DeleteMovie(uow, clock)

    @provide(scope=Scope.REQUEST)
    def open_movie(self, uow: UnitOfWork) -> OpenMovie:
        return OpenMovie(uow)

    @provide(scope=Scope.REQUEST)
    def generate(self, uow: UnitOfWork, vault: AccessCodeVault) -> GenerateAccessCodes:
        return GenerateAccessCodes(uow, vault)

    @provide(scope=Scope.REQUEST)
    def revoke(self, uow: UnitOfWork) -> RevokeUnusedCodes:
        return RevokeUnusedCodes(uow)

    @provide(scope=Scope.REQUEST)
    def redeem(self, uow: UnitOfWork, vault: AccessCodeVault, clock: Clock) -> RedeemAccessCode:
        return RedeemAccessCode(uow, vault, clock)

    @provide(scope=Scope.REQUEST)
    def stats(self, uow: UnitOfWork) -> GetMovieStats:
        return GetMovieStats(uow)

    @provide(scope=Scope.REQUEST)
    def set_key(self, uow: UnitOfWork, cipher: TokenCipher, clock: Clock) -> SetCheckoutKey:
        return SetCheckoutKey(uow, cipher, clock)

    @provide(scope=Scope.REQUEST)
    def account(self, uow: UnitOfWork) -> GetPaymentAccount:
        return GetPaymentAccount(uow)

    @provide(scope=Scope.REQUEST)
    def start_purchase(
        self,
        uow: UnitOfWork,
        clock: Clock,
        cipher: TokenCipher,
        merchants: CheckoutGatewayFactory,
        urls: MoviePurchaseWebhookUrls,
    ) -> StartMoviePurchase:
        return StartMoviePurchase(uow, clock, cipher, merchants, urls, PURCHASE_TTL)

    @provide(scope=Scope.REQUEST)
    def confirm_purchase(
        self,
        uow: UnitOfWork,
        clock: Clock,
        cipher: TokenCipher,
        merchants: CheckoutGatewayFactory,
        vault: AccessCodeVault,
    ) -> ConfirmMoviePurchase:
        return ConfirmMoviePurchase(uow, clock, cipher, merchants, vault)


class BotsProvider(Provider):
    @provide(scope=Scope.APP)
    def catalog(self) -> Catalog:
        return DEFAULT_CATALOG

    @provide(scope=Scope.REQUEST)
    def resolve_tenant(
        self, uow: UnitOfWork, cipher: TokenCipher, clock: Clock
    ) -> ResolveTenantBot:
        return ResolveTenantBot(uow, cipher, clock)

    @provide(scope=Scope.REQUEST)
    def create_bot(
        self,
        uow: UnitOfWork,
        telegram: TelegramBotApi,
        cipher: TokenCipher,
        webhooks: BotWebhooks,
        catalog: Catalog,
        clock: Clock,
    ) -> CreateBot:
        return CreateBot(uow, telegram, cipher, webhooks, catalog, clock)

    @provide(scope=Scope.REQUEST)
    def renew_bot(
        self,
        uow: UnitOfWork,
        telegram: TelegramBotApi,
        cipher: TokenCipher,
        webhooks: BotWebhooks,
        catalog: Catalog,
        clock: Clock,
    ) -> RenewBot:
        return RenewBot(uow, telegram, cipher, webhooks, catalog, clock)

    @provide(scope=Scope.REQUEST)
    def suspend_expired(
        self, uow: UnitOfWork, telegram: TelegramBotApi, cipher: TokenCipher, clock: Clock
    ) -> SuspendExpiredBots:
        return SuspendExpiredBots(uow, telegram, cipher, clock)


class DatabaseProvider(Provider):
    @provide(scope=Scope.APP)
    async def engine(self, settings: Settings) -> AsyncIterator[AsyncEngine]:
        engine = create_engine(settings.db)
        yield engine
        await engine.dispose()

    @provide(scope=Scope.APP)
    def session_factory(self, engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
        return create_session_factory(engine)

    @provide(scope=Scope.REQUEST)
    def unit_of_work(self, session_factory: async_sessionmaker[AsyncSession]) -> UnitOfWork:
        return SqlAlchemyUnitOfWork(session_factory)


class BillingProvider(Provider):
    """Provider-independent billing jobs."""

    @provide(scope=Scope.REQUEST)
    def expire_stale(
        self, uow: UnitOfWork, clock: Clock, settings: Settings
    ) -> ExpireStaleDeposits:
        grace = (
            timedelta(minutes=settings.humo.late_payment_grace_minutes)
            if settings.humo
            else DEFAULT_DEPOSIT_GRACE
        )
        return ExpireStaleDeposits(uow, clock, grace=grace)


class NotificationsProvider(Provider):
    """Outbox delivery through the platform bot (run by the worker)."""

    renderer = provide(PlatformNotificationRenderer, scope=Scope.APP, provides=NotificationRenderer)

    @provide(scope=Scope.REQUEST)
    def deliver(
        self,
        uow: UnitOfWork,
        telegram: TelegramBotApi,
        renderer: NotificationRenderer,
        clock: Clock,
        settings: Settings,
    ) -> DeliverNotifications:
        return DeliverNotifications(
            uow,
            telegram,
            renderer,
            clock,
            token=settings.telegram.platform_bot_token.get_secret_value(),
        )

    @provide(scope=Scope.REQUEST)
    def daily_summary(self, uow: UnitOfWork, clock: Clock, settings: Settings) -> QueueDailySummary:
        admin = settings.telegram.admin_id
        return QueueDailySummary(
            uow, clock, admin=TelegramUserId(admin) if admin is not None else None
        )


class CheckoutProvider(Provider):
    """Checkout.uz bindings; registered only when ``settings.checkout`` is configured."""

    @provide(scope=Scope.APP)
    def checkout_settings(self, settings: Settings) -> CheckoutSettings:
        if settings.checkout is None:  # pragma: no cover - guarded by default_providers
            raise RuntimeError("Checkout.uz is not configured")
        return settings.checkout

    @provide(scope=Scope.APP)
    def gateway(self, cfg: CheckoutSettings, http: httpx.AsyncClient) -> CheckoutGateway:
        return CheckoutUzClient.from_settings(cfg, http)

    @provide(scope=Scope.APP)
    def signer(self, cfg: CheckoutSettings) -> WebhookTokenSigner:
        return WebhookTokenSigner(cfg.webhook_secret.get_secret_value().encode())

    @provide(scope=Scope.APP)
    def webhook_urls(self, settings: Settings, signer: WebhookTokenSigner) -> CheckoutWebhookUrls:
        return CheckoutWebhookUrls(str(settings.app.public_url), signer)

    @provide(scope=Scope.REQUEST)
    def create_deposit(
        self,
        uow: UnitOfWork,
        gateway: CheckoutGateway,
        urls: CheckoutWebhookUrls,
        clock: Clock,
        cfg: CheckoutSettings,
    ) -> CreateCheckoutDeposit:
        return CreateCheckoutDeposit(
            uow, gateway, urls, clock, timedelta(seconds=cfg.invoice_ttl_seconds)
        )

    @provide(scope=Scope.REQUEST)
    def confirm_deposit(
        self, uow: UnitOfWork, gateway: CheckoutGateway, clock: Clock
    ) -> ConfirmCheckoutDeposit:
        return ConfirmCheckoutDeposit(uow, gateway, clock)

    @provide(scope=Scope.REQUEST)
    def reconcile(
        self, uow: UnitOfWork, confirm: ConfirmCheckoutDeposit, clock: Clock
    ) -> ReconcileCheckoutDeposits:
        # Give the webhook a head start before falling back to polling.
        return ReconcileCheckoutDeposits(uow, confirm, clock, min_age=timedelta(minutes=2))


class HumoProvider(Provider):
    """HUMO auto-pay bindings; registered only when ``settings.humo`` is configured."""

    @provide(scope=Scope.APP)
    def humo_settings(self, settings: Settings) -> HumoSettings:
        if settings.humo is None:  # pragma: no cover - guarded by default_providers
            raise RuntimeError("HUMO auto-pay is not configured")
        return settings.humo

    @provide(scope=Scope.APP)
    def target(self, cfg: HumoSettings) -> HumoTransferTarget:
        return HumoTransferTarget(card_number=cfg.card_number, card_holder=cfg.card_holder)

    @provide(scope=Scope.REQUEST)
    def create_deposit(
        self, uow: UnitOfWork, clock: Clock, target: HumoTransferTarget, cfg: HumoSettings
    ) -> CreateHumoDeposit:
        return CreateHumoDeposit(
            uow,
            clock,
            target,
            ttl=timedelta(minutes=cfg.deposit_ttl_minutes),
            late_payment_grace=timedelta(minutes=cfg.late_payment_grace_minutes),
        )

    @provide(scope=Scope.REQUEST)
    def match_payment(self, uow: UnitOfWork, clock: Clock) -> MatchHumoPayment:
        return MatchHumoPayment(uow, clock)


def default_providers(settings: Settings) -> tuple[Provider, ...]:
    providers: list[Provider] = [
        InfrastructureProvider(),
        SecurityProvider(),
        RedisProvider(),
        TelegramProvider(),
        DatabaseProvider(),
        UsersProvider(),
        BotsProvider(),
        TenantsProvider(),
        MoviesProvider(),
        BillingProvider(),
        NotificationsProvider(),
    ]
    if settings.checkout is not None:
        providers.append(CheckoutProvider())
    if settings.humo is not None:
        providers.append(HumoProvider())
    return tuple(providers)


def build_container(settings: Settings, *providers: Provider) -> AsyncContainer:
    """Create the application container.

    Pass providers explicitly to swap or extend bindings (tests, individual entrypoints);
    with none given, the production providers for the configured features are used.
    """
    return make_async_container(
        ConfigProvider(),
        *(providers or default_providers(settings)),
        context={Settings: settings},
    )
