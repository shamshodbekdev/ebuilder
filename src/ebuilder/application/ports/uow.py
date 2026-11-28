from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self

if TYPE_CHECKING:
    from types import TracebackType

    from ebuilder.application.ports.ledger import Ledger
    from ebuilder.application.ports.repositories import (
        BotRepository,
        DepositRepository,
        UserRepository,
    )
    from ebuilder.application.ports.tenants import FeedbackRepository, TenantMemberRepository


class UnitOfWork(Protocol):
    """One business transaction.

    Use it as ``async with uow: ...; await uow.commit()``. Leaving the block without committing,
    or because of an exception, rolls back every change made through the repositories and
    the ledger.
    """

    @property
    def users(self) -> UserRepository: ...

    @property
    def bots(self) -> BotRepository: ...

    @property
    def deposits(self) -> DepositRepository: ...

    @property
    def ledger(self) -> Ledger: ...

    @property
    def members(self) -> TenantMemberRepository: ...

    @property
    def feedback(self) -> FeedbackRepository: ...

    async def __aenter__(self) -> Self: ...

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...
