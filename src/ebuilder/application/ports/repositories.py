"""Persistence ports.

Repositories load and store aggregates. They never commit; the ``UnitOfWork`` owns the
transaction boundary, so a use case either persists everything it changed or nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.domain.billing.entities import Deposit, DepositId, PaymentProvider
    from ebuilder.domain.bots.entities import Bot, BotId
    from ebuilder.domain.users.entities import TelegramUserId, User, UserId


class UserRepository(Protocol):
    async def get(self, user_id: UserId) -> User | None: ...

    async def get_by_telegram_id(self, telegram_id: TelegramUserId) -> User | None: ...

    async def add(self, user: User) -> User:
        """Insert a new user (and its zero balance); returns it with ``id`` populated."""
        ...

    async def save(self, user: User) -> None: ...


class BotRepository(Protocol):
    async def get(self, bot_id: BotId) -> Bot | None: ...

    async def get_by_webhook_id(self, webhook_id: str) -> Bot | None: ...

    async def get_live_by_telegram_id(self, telegram_bot_id: int) -> Bot | None:
        """The non-deleted bot registered for this Telegram bot id, if any."""
        ...

    async def list_by_owner(self, owner_id: UserId) -> Sequence[Bot]:
        """Non-deleted bots of an owner, newest first."""
        ...

    async def add(self, bot: Bot) -> None: ...

    async def save(self, bot: Bot) -> None: ...


class DepositRepository(Protocol):
    async def get(self, deposit_id: DepositId, *, for_update: bool = False) -> Deposit | None:
        """Load a deposit. ``for_update`` takes a row lock until the unit of work ends, which
        serialises concurrent callbacks for the same deposit."""
        ...

    async def get_by_external_id(
        self, provider: PaymentProvider, external_id: str, *, for_update: bool = False
    ) -> Deposit | None: ...

    async def add(self, deposit: Deposit) -> None: ...

    async def save(self, deposit: Deposit) -> None: ...
