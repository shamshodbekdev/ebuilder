"""Persistence ports.

Repositories load and store aggregates. They never commit; the ``UnitOfWork`` owns the
transaction boundary, so a use case either persists everything it changed or nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from ebuilder.domain.billing.entities import Deposit, DepositId, PaymentProvider
    from ebuilder.domain.bots.entities import Bot, BotId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import TelegramUserId, User, UserId


@dataclass(frozen=True, slots=True)
class FleetSnapshot:
    """Bot counts for the admin's daily summary."""

    active: int
    expiring_soon: int  # active, but paid_until falls within the horizon
    ended: int  # suspended, with paid_until inside the reporting window
    ended_usernames: tuple[str, ...]  # a sample of those, most recent first


@dataclass(frozen=True, slots=True)
class DepositTotals:
    count: int
    amount: Money


class UserRepository(Protocol):
    async def get(self, user_id: UserId) -> User | None: ...

    async def get_by_telegram_id(self, telegram_id: TelegramUserId) -> User | None: ...

    async def add(self, user: User) -> User:
        """Insert a new user (and its zero balance); returns it with ``id`` populated.

        Raises ``DuplicateUserError`` if the Telegram id is already registered.
        """
        ...

    async def save(self, user: User) -> None: ...


class BotRepository(Protocol):
    async def get(self, bot_id: BotId, *, for_update: bool = False) -> Bot | None:
        """Load a bot. ``for_update`` locks the row until the unit of work ends, which
        serialises renewals (and the expiry job) for the same bot."""
        ...

    async def get_by_webhook_id(self, webhook_id: str) -> Bot | None: ...

    async def get_live_by_telegram_id(self, telegram_bot_id: int) -> Bot | None:
        """The non-deleted bot registered for this Telegram bot id, if any."""
        ...

    async def list_by_owner(self, owner_id: UserId) -> Sequence[Bot]:
        """Non-deleted bots of an owner, newest first."""
        ...

    async def add(self, bot: Bot) -> None:
        """Insert a bot. Raises ``DuplicateBotError`` if the Telegram bot is already live on
        the platform (or the webhook id collides)."""
        ...

    async def save(self, bot: Bot) -> None: ...

    async def list_expired(self, now: datetime, *, limit: int) -> Sequence[Bot]:
        """Active bots whose ``paid_until`` has passed, oldest expiry first, each row locked
        until the unit of work ends. Rows locked elsewhere are skipped, not waited for."""
        ...

    async def fleet_snapshot(
        self, *, since: datetime, until: datetime, horizon: datetime, sample: int
    ) -> FleetSnapshot:
        """Counts as of ``until``: subscriptions that ended in [since, until) and stayed
        suspended, and active bots that expire before ``horizon``."""
        ...


class DepositRepository(Protocol):
    async def get(self, deposit_id: DepositId, *, for_update: bool = False) -> Deposit | None:
        """Load a deposit. ``for_update`` takes a row lock until the unit of work ends, which
        serialises concurrent callbacks for the same deposit."""
        ...

    async def get_by_external_id(
        self, provider: PaymentProvider, external_id: str, *, for_update: bool = False
    ) -> Deposit | None: ...

    async def find_pending_by_amount(
        self, provider: PaymentProvider, amount: Money, *, for_update: bool = False
    ) -> Deposit | None:
        """The pending deposit with exactly this amount (unique per provider for HUMO)."""
        ...

    async def list_pending(
        self, provider: PaymentProvider, *, created_before: datetime, limit: int
    ) -> Sequence[Deposit]:
        """Oldest-first pending deposits, for reconciliation with the provider."""
        ...

    async def expire_pending(self, provider: PaymentProvider, *, expired_before: datetime) -> int:
        """Bulk-expire pending deposits whose ``expires_at`` is before the cutoff.

        Returns the number of deposits expired.
        """
        ...

    async def add(self, deposit: Deposit) -> None:
        """Insert a deposit. Raises ``DuplicateDepositError`` when it would violate a
        uniqueness rule (e.g. a pending HUMO deposit with the same amount)."""
        ...

    async def save(self, deposit: Deposit) -> None: ...

    async def settled_totals(self, *, since: datetime, until: datetime) -> DepositTotals:
        """Number and sum of deposits paid in [since, until), across providers."""
        ...


class DuplicateDepositError(Exception):
    """Raised by ``DepositRepository.add`` on a uniqueness conflict."""


class DuplicateBotError(Exception):
    """Raised by ``BotRepository.add`` on a uniqueness conflict."""


class DuplicateUserError(Exception):
    """Raised by ``UserRepository.add`` when the Telegram id already exists."""
