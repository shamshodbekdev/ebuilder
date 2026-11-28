"""In-memory implementations of application ports, for fast use-case tests.

They follow the same contracts as the SQL adapters: changes become visible only on commit,
ledger posting is idempotent by key, and debits cannot overdraw. The integration tests check
the real adapters against the same behaviour.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Self

from ebuilder.application.ports.ledger import PostingResult
from ebuilder.application.ports.payments import (
    Invoice,
    PaymentGatewayError,
    ProviderPayment,
    ProviderPaymentStatus,
)
from ebuilder.application.ports.repositories import (
    DepositTotals,
    DuplicateBotError,
    DuplicateDepositError,
    DuplicateUserError,
    FleetSnapshot,
)
from ebuilder.application.ports.telegram import (
    BotIdentity,
    InvalidBotTokenError,
    RecipientUnavailableError,
    TelegramApiError,
)
from ebuilder.application.ports.tenants import DuplicateFeedbackError, DuplicateMemberError
from ebuilder.domain.billing.entities import (
    Balance,
    Deposit,
    DepositId,
    DepositStatus,
    InsufficientFundsError,
    LedgerEntry,
    LedgerEntryId,
    PaymentProvider,
)
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.feedback import (
    Feedback,
    FeedbackId,
    FeedbackStats,
    FeedbackStatus,
)
from ebuilder.domain.tenants.members import ReferrerRank, TenantMember
from ebuilder.domain.tenants.movies import (
    AccessCode,
    AccessCodeId,
    Movie,
    MovieId,
    MoviePurchase,
    PaymentAccount,
    PurchaseId,
)
from ebuilder.domain.users.entities import TelegramUserId, User, UserId

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

    from ebuilder.domain.bots.entities import Bot, BotId
    from ebuilder.domain.notifications.entities import Notification, NotificationId


class FakeClock:
    def __init__(self, now: datetime | None = None) -> None:
        self.current = now or datetime(2026, 11, 27, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.current


@dataclass
class _State:
    users: dict[UserId, User] = field(default_factory=dict)
    balances: dict[UserId, int] = field(default_factory=dict)
    deposits: dict[DepositId, Deposit] = field(default_factory=dict)
    bots: dict[BotId, Bot] = field(default_factory=dict)
    entries: list[LedgerEntry] = field(default_factory=list)
    members: dict[tuple[BotId, int], TenantMember] = field(default_factory=dict)
    feedback: dict[FeedbackId, Feedback] = field(default_factory=dict)
    movies: dict[MovieId, Movie] = field(default_factory=dict)
    access_codes: dict[AccessCodeId, AccessCode] = field(default_factory=dict)
    purchases: dict[PurchaseId, MoviePurchase] = field(default_factory=dict)
    payment_accounts: dict[BotId, PaymentAccount] = field(default_factory=dict)
    notifications: dict[NotificationId, Notification] = field(default_factory=dict)


class FakeDatabase:
    """Committed state shared by every FakeUnitOfWork created from it."""

    def __init__(self) -> None:
        self.state = _State()
        self.commits = 0

    def add_user(self, telegram_id: int = 1, *, banned: bool = False) -> User:
        uid = UserId(len(self.state.users) + 1)
        user = User(id=uid, telegram_id=TelegramUserId(telegram_id), first_name="T")
        if banned:
            user.ban()
        self.state.users[uid] = user
        self.state.balances[uid] = 0
        return user

    def balance(self, user_id: UserId | None) -> int:
        assert user_id is not None
        return self.state.balances[user_id]


class _Users:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def get(self, user_id: UserId) -> User | None:
        return copy.deepcopy(self._s.users.get(user_id))

    async def get_by_telegram_id(self, telegram_id: TelegramUserId) -> User | None:
        return next(
            (copy.deepcopy(u) for u in self._s.users.values() if u.telegram_id == telegram_id),
            None,
        )

    async def add(self, user: User) -> User:
        if any(u.telegram_id == user.telegram_id for u in self._s.users.values()):
            raise DuplicateUserError("conflict")
        user.id = UserId(len(self._s.users) + 1)
        self._s.users[user.id] = copy.deepcopy(user)
        self._s.balances[user.id] = 0
        return user

    async def save(self, user: User) -> None:
        assert user.id is not None
        self._s.users[user.id] = copy.deepcopy(user)


class _Bots:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def get(self, bot_id: BotId, *, for_update: bool = False) -> Bot | None:
        return copy.deepcopy(self._s.bots.get(bot_id))

    async def get_by_webhook_id(self, webhook_id: str) -> Bot | None:
        return next(
            (copy.deepcopy(b) for b in self._s.bots.values() if b.webhook_id == webhook_id), None
        )

    async def get_live_by_telegram_id(self, telegram_bot_id: int) -> Bot | None:
        return next(
            (
                copy.deepcopy(b)
                for b in self._s.bots.values()
                if b.telegram_bot_id == telegram_bot_id and b.status.value != "deleted"
            ),
            None,
        )

    async def list_by_owner(self, owner_id: UserId) -> Sequence[Bot]:
        return [
            copy.deepcopy(b)
            for b in self._s.bots.values()
            if b.owner_id == owner_id and b.status.value != "deleted"
        ]

    async def add(self, bot: Bot) -> None:
        for b in self._s.bots.values():
            live_clash = b.telegram_bot_id == bot.telegram_bot_id and b.status.value != "deleted"
            if live_clash or b.webhook_id == bot.webhook_id:
                raise DuplicateBotError("conflict")
        self._s.bots[bot.id] = copy.deepcopy(bot)

    async def save(self, bot: Bot) -> None:
        self._s.bots[bot.id] = copy.deepcopy(bot)

    async def list_expired(self, now: datetime, *, limit: int) -> Sequence[Bot]:
        expired = [
            b for b in self._s.bots.values() if b.status.value == "active" and b.paid_until <= now
        ]
        return [copy.deepcopy(b) for b in sorted(expired, key=lambda b: b.paid_until)[:limit]]

    async def fleet_snapshot(
        self, *, since: datetime, until: datetime, horizon: datetime, sample: int
    ) -> FleetSnapshot:
        bots = list(self._s.bots.values())
        active = [b for b in bots if b.status.value == "active"]
        ended = sorted(
            (b for b in bots if b.status.value == "suspended" and since <= b.paid_until < until),
            key=lambda b: b.paid_until,
            reverse=True,
        )
        return FleetSnapshot(
            active=len(active),
            expiring_soon=sum(b.paid_until < horizon for b in active),
            ended=len(ended),
            ended_usernames=tuple(b.username for b in ended[:sample]),
        )


class _Deposits:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def get(self, deposit_id: DepositId, *, for_update: bool = False) -> Deposit | None:
        return copy.deepcopy(self._s.deposits.get(deposit_id))

    async def get_by_external_id(
        self, provider: PaymentProvider, external_id: str, *, for_update: bool = False
    ) -> Deposit | None:
        return next(
            (
                copy.deepcopy(d)
                for d in self._s.deposits.values()
                if d.provider is provider and d.external_id == external_id
            ),
            None,
        )

    async def find_pending_by_amount(
        self, provider: PaymentProvider, amount: Money, *, for_update: bool = False
    ) -> Deposit | None:
        return next(
            (
                copy.deepcopy(d)
                for d in self._s.deposits.values()
                if d.provider is provider
                and d.status is DepositStatus.PENDING
                and d.amount == amount
            ),
            None,
        )

    async def list_pending(
        self, provider: PaymentProvider, *, created_before: datetime, limit: int
    ) -> Sequence[Deposit]:
        found = [
            copy.deepcopy(d)
            for d in self._s.deposits.values()
            if d.provider is provider
            and d.status is DepositStatus.PENDING
            and d.created_at < created_before
        ]
        return sorted(found, key=lambda d: d.created_at)[:limit]

    async def expire_pending(self, provider: PaymentProvider, *, expired_before: datetime) -> int:
        count = 0
        for d in self._s.deposits.values():
            if (
                d.provider is provider
                and d.status is DepositStatus.PENDING
                and d.expires_at < expired_before
            ):
                d.status = DepositStatus.EXPIRED
                count += 1
        return count

    async def add(self, deposit: Deposit) -> None:
        for d in self._s.deposits.values():
            same_external = (
                deposit.external_id is not None
                and d.provider is deposit.provider
                and d.external_id == deposit.external_id
            )
            humo_clash = (
                deposit.provider is PaymentProvider.HUMO
                and d.provider is PaymentProvider.HUMO
                and d.status is DepositStatus.PENDING
                and d.amount == deposit.amount
            )
            if same_external or humo_clash:
                raise DuplicateDepositError("conflict")
        self._s.deposits[deposit.id] = copy.deepcopy(deposit)

    async def settled_totals(self, *, since: datetime, until: datetime) -> DepositTotals:
        paid = [
            d
            for d in self._s.deposits.values()
            if d.status is DepositStatus.SUCCEEDED and d.paid_at and since <= d.paid_at < until
        ]
        return DepositTotals(len(paid), Money(sum(d.amount.tiyin for d in paid)))

    async def save(self, deposit: Deposit) -> None:
        self._s.deposits[deposit.id] = copy.deepcopy(deposit)


class _Ledger:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def post(self, entry: LedgerEntry) -> PostingResult:
        for existing in self._s.entries:
            if existing.idempotency_key == entry.idempotency_key:
                return PostingResult(entry=existing, applied=False)
        new_balance = self._s.balances[entry.user_id] + entry.amount
        if new_balance < 0:
            raise InsufficientFundsError
        self._s.balances[entry.user_id] = new_balance
        posted = replace(
            entry,
            id=LedgerEntryId(len(self._s.entries) + 1),
            balance_after=Money(new_balance),
        )
        self._s.entries.append(posted)
        return PostingResult(entry=posted, applied=True)

    async def balance(self, user_id: UserId) -> Balance:
        return Balance(user_id=user_id, amount=Money(self._s.balances[user_id]))

    async def history(
        self, user_id: UserId, *, limit: int = 20, before_id: int | None = None
    ) -> Sequence[LedgerEntry]:
        rows = [e for e in reversed(self._s.entries) if e.user_id == user_id]
        if before_id is not None:
            rows = [e for e in rows if e.id is not None and e.id < before_id]
        return rows[:limit]


class _Members:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def get(
        self, bot_id: BotId, telegram_user_id: int, *, for_update: bool = False
    ) -> TenantMember | None:
        return copy.deepcopy(self._s.members.get((bot_id, telegram_user_id)))

    async def add(self, member: TenantMember) -> TenantMember:
        key = (member.bot_id, member.telegram_user_id)
        if key in self._s.members:
            raise DuplicateMemberError("conflict")
        self._s.members[key] = copy.deepcopy(member)
        return member

    async def save(self, member: TenantMember) -> None:
        stored = self._s.members[(member.bot_id, member.telegram_user_id)]
        stored.first_name, stored.username, stored.language, stored.blocked_at = (
            member.first_name,
            member.username,
            member.language,
            member.blocked_at,
        )

    async def count(self, bot_id: BotId, *, joined_since: datetime | None = None) -> int:
        return sum(
            1
            for (b, _), m in self._s.members.items()
            if b == bot_id
            and (joined_since is None or (m.joined_at or joined_since) >= joined_since)
        )

    async def invited_count(self, bot_id: BotId, referrer_telegram_id: int) -> int:
        return sum(
            1
            for (b, _), m in self._s.members.items()
            if b == bot_id and m.referrer_telegram_id == referrer_telegram_id
        )

    async def top_referrers(self, bot_id: BotId, *, limit: int) -> Sequence[ReferrerRank]:
        mine = [m for (b, _), m in self._s.members.items() if b == bot_id]
        ranks = []
        for m in mine:
            invited = sum(1 for x in mine if x.referrer_telegram_id == m.telegram_user_id)
            if invited:
                ranks.append((m, invited))
        ranks.sort(key=lambda r: (-r[1], r[0].joined_at or datetime.min.replace(tzinfo=UTC)))
        return [ReferrerRank(m.telegram_user_id, m.first_name, n) for m, n in ranks[:limit]]


class _Feedback:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def add(self, feedback: Feedback) -> Feedback:
        for f in self._s.feedback.values():
            if (f.bot_id, f.sender_telegram_id, f.sender_message_id) == (
                feedback.bot_id,
                feedback.sender_telegram_id,
                feedback.sender_message_id,
            ):
                raise DuplicateFeedbackError("conflict")
        stored = copy.deepcopy(feedback)
        stored.id = FeedbackId(len(self._s.feedback) + 1)
        self._s.feedback[stored.id] = stored
        return copy.deepcopy(stored)

    async def get(self, feedback_id: FeedbackId) -> Feedback | None:
        return copy.deepcopy(self._s.feedback.get(feedback_id))

    async def by_owner_message(self, bot_id: BotId, owner_message_id: int) -> Feedback | None:
        for f in self._s.feedback.values():
            if f.bot_id == bot_id and f.owner_message_id == owner_message_id:
                return copy.deepcopy(f)
        return None

    async def save(self, feedback: Feedback) -> None:
        assert feedback.id in self._s.feedback
        self._s.feedback[feedback.id] = copy.deepcopy(feedback)

    async def sent_since(
        self, bot_id: BotId, sender_telegram_id: int, since: datetime
    ) -> Sequence[datetime]:
        return sorted(
            f.created_at
            for f in self._s.feedback.values()
            if f.bot_id == bot_id
            and f.sender_telegram_id == sender_telegram_id
            and f.status is not FeedbackStatus.FAILED
            and f.created_at is not None
            and f.created_at > since
        )

    async def stats(self, bot_id: BotId, *, since: datetime) -> FeedbackStats:
        mine = [
            f
            for f in self._s.feedback.values()
            if f.bot_id == bot_id and f.status is not FeedbackStatus.FAILED
        ]
        return FeedbackStats(
            total=len(mine),
            since=sum(1 for f in mine if f.created_at and f.created_at >= since),
            unanswered=sum(
                1 for f in mine if f.status is FeedbackStatus.DELIVERED and f.answered_at is None
            ),
        )


class FakeUnitOfWork:
    """Works on a private copy of the database state; ``commit`` publishes it."""

    def __init__(self, db: FakeDatabase) -> None:
        self._db = db
        self._work: _State | None = None

    @property
    def users(self) -> _Users:
        return _Users(self._require())

    @property
    def bots(self) -> _Bots:
        return _Bots(self._require())

    @property
    def deposits(self) -> _Deposits:
        return _Deposits(self._require())

    @property
    def ledger(self) -> _Ledger:
        return _Ledger(self._require())

    @property
    def members(self) -> _Members:
        return _Members(self._require())

    @property
    def feedback(self) -> _Feedback:
        return _Feedback(self._require())

    @property
    def movies(self) -> fakes_movies.FakeMovies:
        return fakes_movies.FakeMovies(self._require())

    @property
    def access_codes(self) -> fakes_movies.FakeAccessCodes:
        return fakes_movies.FakeAccessCodes(self._require())

    @property
    def movie_purchases(self) -> fakes_movies.FakePurchases:
        return fakes_movies.FakePurchases(self._require())

    @property
    def payment_accounts(self) -> fakes_movies.FakePaymentAccounts:
        return fakes_movies.FakePaymentAccounts(self._require())

    @property
    def notifications(self) -> fakes_notifications.FakeNotifications:
        return fakes_notifications.FakeNotifications(self._require())

    async def __aenter__(self) -> Self:
        if self._work is not None:
            raise RuntimeError("unit of work is already active")
        self._work = copy.deepcopy(self._db.state)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._work = None

    async def commit(self) -> None:
        self._db.state = copy.deepcopy(self._require())
        self._db.commits += 1

    async def rollback(self) -> None:
        self._work = copy.deepcopy(self._db.state)

    def _require(self) -> _State:
        if self._work is None:
            raise RuntimeError("unit of work is not active")
        return self._work


class FakeCheckoutGateway:
    """Scriptable Checkout.uz stand-in."""

    def __init__(self) -> None:
        self.invoices: dict[DepositId, Invoice] = {}
        self.payments: dict[str, ProviderPayment] = {}
        self.fail_create = False
        self.fail_status = False
        self.status_calls = 0

    async def create_invoice(
        self,
        *,
        deposit_id: DepositId,
        amount: Money,
        description: str,
        webhook_url: str,
        expire_seconds: int,
    ) -> Invoice:
        if self.fail_create:
            raise PaymentGatewayError("down")
        invoice = self.invoices.get(deposit_id) or Invoice(
            external_id=f"uuid-{deposit_id}", pay_url=f"https://checkout.uz/pay/{deposit_id}"
        )
        self.invoices[deposit_id] = invoice
        self.payments.setdefault(
            invoice.external_id,
            ProviderPayment(invoice.external_id, ProviderPaymentStatus.PENDING, amount),
        )
        self.last_webhook_url = webhook_url
        return invoice

    async def get_payment(self, external_id: str) -> ProviderPayment:
        self.status_calls += 1
        if self.fail_status:
            raise PaymentGatewayError("down")
        return self.payments[external_id]

    def set_status(
        self, external_id: str, status: ProviderPaymentStatus, amount: Money | None = None
    ) -> None:
        current = self.payments[external_id]
        self.payments[external_id] = replace(
            current, status=status, amount=amount or current.amount
        )


class FakeTelegramApi:
    """Records Bot API calls; tokens map to identities via ``register``."""

    def __init__(self) -> None:
        self.identities: dict[str, BotIdentity] = {}
        self.webhooks: dict[str, dict[str, object]] = {}
        self.deleted: list[str] = []
        self.fail_set_webhook = False
        self.fail_get_me = False
        self.sent: list[tuple[str, int, str]] = []
        self.unreachable: set[int] = set()
        # Raised, in order, by the next send_message calls (to script outages and limits).
        self.send_errors: list[Exception] = []
        self.delete_errors: dict[str, Exception] = {}  # token -> error raised by deleteWebhook
        self.dropped_pending: list[bool] = []

    def register(self, token: str, bot_id: int, username: str) -> None:
        self.identities[token] = BotIdentity(id=bot_id, username=username, first_name=username)

    async def get_me(self, token: str) -> BotIdentity:
        if self.fail_get_me:
            raise TelegramApiError("down")
        try:
            return self.identities[token]
        except KeyError:
            raise InvalidBotTokenError("unknown token") from None

    async def set_webhook(
        self, token: str, *, url: str, secret_token: str, allowed_updates: Sequence[str]
    ) -> None:
        if self.fail_set_webhook:
            raise TelegramApiError("down")
        self.webhooks[token] = {
            "url": url,
            "secret_token": secret_token,
            "allowed_updates": list(allowed_updates),
        }

    async def delete_webhook(self, token: str, *, drop_pending_updates: bool = False) -> None:
        if token in self.delete_errors:
            raise self.delete_errors[token]
        self.dropped_pending.append(drop_pending_updates)
        self.webhooks.pop(token, None)
        self.deleted.append(token)

    async def send_message(self, token: str, chat_id: int, text: str) -> None:
        if chat_id in self.unreachable:
            raise RecipientUnavailableError("Forbidden: bot was blocked by the user")
        if self.send_errors:
            raise self.send_errors.pop(0)
        self.sent.append((token, chat_id, text))


# Imported last: fakes_movies builds on FakeCheckoutGateway defined above.
from tests import fakes_movies, fakes_notifications  # noqa: E402
