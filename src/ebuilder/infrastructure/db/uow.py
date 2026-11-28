from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from ebuilder.infrastructure.db.ledger import SqlLedger
from ebuilder.infrastructure.db.repositories.bots import SqlBotRepository
from ebuilder.infrastructure.db.repositories.deposits import SqlDepositRepository
from ebuilder.infrastructure.db.repositories.feedback import SqlFeedbackRepository
from ebuilder.infrastructure.db.repositories.members import SqlTenantMemberRepository
from ebuilder.infrastructure.db.repositories.movies import (
    SqlAccessCodeRepository,
    SqlMoviePurchaseRepository,
    SqlMovieRepository,
    SqlPaymentAccountRepository,
)
from ebuilder.infrastructure.db.repositories.notifications import SqlNotificationRepository
from ebuilder.infrastructure.db.repositories.users import SqlUserRepository

if TYPE_CHECKING:
    from types import TracebackType

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@dataclass(frozen=True, slots=True)
class _Active:
    session: AsyncSession
    users: SqlUserRepository
    bots: SqlBotRepository
    deposits: SqlDepositRepository
    ledger: SqlLedger
    members: SqlTenantMemberRepository
    feedback: SqlFeedbackRepository
    movies: SqlMovieRepository
    access_codes: SqlAccessCodeRepository
    movie_purchases: SqlMoviePurchaseRepository
    payment_accounts: SqlPaymentAccountRepository
    notifications: SqlNotificationRepository


class SqlAlchemyUnitOfWork:
    """``UnitOfWork`` backed by one ``AsyncSession`` (one DB transaction) per ``async with``.

    Repositories are only reachable while the block is active, so they cannot be used outside a
    transaction by accident.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._active: _Active | None = None

    @property
    def users(self) -> SqlUserRepository:
        return self._require().users

    @property
    def bots(self) -> SqlBotRepository:
        return self._require().bots

    @property
    def deposits(self) -> SqlDepositRepository:
        return self._require().deposits

    @property
    def ledger(self) -> SqlLedger:
        return self._require().ledger

    @property
    def members(self) -> SqlTenantMemberRepository:
        return self._require().members

    @property
    def feedback(self) -> SqlFeedbackRepository:
        return self._require().feedback

    @property
    def movies(self) -> SqlMovieRepository:
        return self._require().movies

    @property
    def access_codes(self) -> SqlAccessCodeRepository:
        return self._require().access_codes

    @property
    def movie_purchases(self) -> SqlMoviePurchaseRepository:
        return self._require().movie_purchases

    @property
    def payment_accounts(self) -> SqlPaymentAccountRepository:
        return self._require().payment_accounts

    @property
    def notifications(self) -> SqlNotificationRepository:
        return self._require().notifications

    async def __aenter__(self) -> Self:
        if self._active is not None:
            raise RuntimeError("unit of work is already active; nested use is not supported")
        session = self._session_factory()
        self._active = _Active(
            session=session,
            users=SqlUserRepository(session),
            bots=SqlBotRepository(session),
            deposits=SqlDepositRepository(session),
            ledger=SqlLedger(session),
            members=SqlTenantMemberRepository(session),
            feedback=SqlFeedbackRepository(session),
            movies=SqlMovieRepository(session),
            access_codes=SqlAccessCodeRepository(session),
            movie_purchases=SqlMoviePurchaseRepository(session),
            payment_accounts=SqlPaymentAccountRepository(session),
            notifications=SqlNotificationRepository(session),
        )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        session = self._require().session
        self._active = None
        try:
            # Anything not explicitly committed is discarded.
            await session.rollback()
        finally:
            await session.close()

    async def commit(self) -> None:
        await self._require().session.commit()

    async def rollback(self) -> None:
        await self._require().session.rollback()

    def _require(self) -> _Active:
        if self._active is None:
            raise RuntimeError("unit of work is not active; use 'async with'")
        return self._active
