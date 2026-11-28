from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from ebuilder.application.ports.movies import (
    DuplicateMovieCodeError,
    DuplicatePendingPurchaseError,
)
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    AccessCode,
    AccessCodeId,
    AccessCodeStatus,
    CodeCounts,
    CodeSource,
    MediaKind,
    Movie,
    MovieId,
    MoviePurchase,
    PaymentAccount,
    PurchaseId,
    PurchaseStatus,
    SalesSummary,
)
from ebuilder.infrastructure.db.models import (
    MovieAccessCodeModel,
    MovieModel,
    MoviePurchaseModel,
    TenantPaymentAccountModel,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

_Mv, _Ac, _Pu, _Pa = MovieModel, MovieAccessCodeModel, MoviePurchaseModel, TenantPaymentAccountModel


async def _insert(
    session: AsyncSession, row: object, constraint: str, error: type[Exception]
) -> None:
    """Insert in a savepoint, translating one unique violation into a port-level error."""
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as exc:
        if constraint in str(exc.orig):
            raise error(str(exc.orig)) from exc
        raise


class SqlMovieRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_code(self, bot_id: BotId) -> int:
        current = await self._session.scalar(
            select(func.coalesce(func.max(_Mv.code), 0)).where(_Mv.bot_id == bot_id)
        )
        return int(current or 0) + 1

    async def add(self, movie: Movie) -> Movie:
        row = _Mv(
            bot_id=movie.bot_id,
            code=movie.code,
            title=movie.title,
            file_id=movie.file_id,
            media_kind=movie.media_kind.value,
            price=movie.price.tiyin if movie.price else None,
        )
        if movie.created_at is not None:
            row.created_at = movie.created_at
        await _insert(self._session, row, "uq_movies_bot_code", DuplicateMovieCodeError)
        await self._session.refresh(row, ["created_at"])
        return _movie(row)

    async def get(self, bot_id: BotId, movie_id: MovieId) -> Movie | None:
        row = await self._session.scalar(
            select(_Mv).where(_Mv.id == movie_id, _Mv.bot_id == bot_id)
        )
        return _movie(row) if row else None

    async def by_code(self, bot_id: BotId, code: int) -> Movie | None:
        row = await self._session.scalar(select(_Mv).where(_Mv.bot_id == bot_id, _Mv.code == code))
        return _movie(row) if row else None

    async def list_available(self, bot_id: BotId, *, offset: int, limit: int) -> Sequence[Movie]:
        rows = await self._session.scalars(
            select(_Mv)
            .where(_Mv.bot_id == bot_id, _Mv.deleted_at.is_(None))
            .order_by(_Mv.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return [_movie(r) for r in rows]

    async def count_available(self, bot_id: BotId) -> int:
        return int(
            await self._session.scalar(
                select(func.count()).where(_Mv.bot_id == bot_id, _Mv.deleted_at.is_(None))
            )
            or 0
        )

    async def save(self, movie: Movie) -> None:
        row = await self._session.get(_Mv, movie.id)
        if row is None or row.bot_id != movie.bot_id:
            raise LookupError("movie does not exist")
        row.title = movie.title
        row.price = movie.price.tiyin if movie.price else None
        row.deleted_at = movie.deleted_at
        await self._session.flush()


class SqlAccessCodeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_many(self, codes: Sequence[AccessCode]) -> Sequence[AccessCode]:
        rows = [
            _Ac(
                bot_id=c.bot_id,
                movie_id=c.movie_id,
                digest=c.digest,
                ciphertext=c.ciphertext,
                source=c.source.value,
                status=c.status.value,
                issued_to=c.issued_to,
            )
            for c in codes
        ]
        self._session.add_all(rows)
        await self._session.flush()
        for row in rows:
            await self._session.refresh(row, ["created_at"])
        return [_code(r) for r in rows]

    async def get(self, code_id: AccessCodeId) -> AccessCode | None:
        row = await self._session.get(_Ac, code_id)
        return _code(row) if row else None

    async def by_digest(
        self, bot_id: BotId, digest: str, *, for_update: bool = False
    ) -> AccessCode | None:
        stmt = select(_Ac).where(_Ac.bot_id == bot_id, _Ac.digest == digest)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        row = await self._session.scalar(stmt)
        return _code(row) if row else None

    async def save(self, code: AccessCode) -> None:
        row = await self._session.get(_Ac, code.id)
        if row is None:
            raise LookupError("access code does not exist")
        row.status = code.status.value
        row.redeemed_by, row.redeemed_at = code.redeemed_by, code.redeemed_at
        await self._session.flush()

    async def has_redeemed(self, bot_id: BotId, movie_id: MovieId, telegram_user_id: int) -> bool:
        return bool(
            await self._session.scalar(
                select(
                    exists().where(
                        _Ac.bot_id == bot_id,
                        _Ac.movie_id == movie_id,
                        _Ac.redeemed_by == telegram_user_id,
                        _Ac.status == AccessCodeStatus.REDEEMED.value,
                    )
                )
            )
        )

    async def counts(self, bot_id: BotId, movie_id: MovieId) -> CodeCounts:
        rows = await self._session.execute(
            select(_Ac.status, func.count())
            .where(_Ac.bot_id == bot_id, _Ac.movie_id == movie_id)
            .group_by(_Ac.status)
        )
        by_status = {status: int(n) for status, n in rows.tuples()}
        return CodeCounts(
            issued=by_status.get(AccessCodeStatus.ISSUED.value, 0),
            redeemed=by_status.get(AccessCodeStatus.REDEEMED.value, 0),
            revoked=by_status.get(AccessCodeStatus.REVOKED.value, 0),
        )

    async def revoke_unused(self, bot_id: BotId, movie_id: MovieId) -> int:
        result = await self._session.execute(
            update(_Ac)
            .where(
                _Ac.bot_id == bot_id,
                _Ac.movie_id == movie_id,
                _Ac.status == AccessCodeStatus.ISSUED.value,
            )
            .values(status=AccessCodeStatus.REVOKED.value, updated_at=func.now())
        )
        return int(result.rowcount)  # type: ignore[attr-defined]  # CursorResult for UPDATE

    async def redeemed_count(self, bot_id: BotId) -> int:
        return int(
            await self._session.scalar(
                select(func.count()).where(
                    _Ac.bot_id == bot_id, _Ac.status == AccessCodeStatus.REDEEMED.value
                )
            )
            or 0
        )


class SqlMoviePurchaseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, purchase: MoviePurchase) -> None:
        row = _Pu(
            id=purchase.id,
            bot_id=purchase.bot_id,
            movie_id=purchase.movie_id,
            buyer_telegram_id=purchase.buyer_telegram_id,
            amount=purchase.amount.tiyin,
            status=purchase.status.value,
            expires_at=purchase.expires_at,
        )
        if purchase.created_at is not None:
            row.created_at = purchase.created_at
        await _insert(
            self._session, row, "uq_movie_purchases_pending", DuplicatePendingPurchaseError
        )

    async def get(
        self, purchase_id: PurchaseId, *, for_update: bool = False
    ) -> MoviePurchase | None:
        stmt = select(_Pu).where(_Pu.id == purchase_id)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        row = await self._session.scalar(stmt)
        return _purchase(row) if row else None

    async def pending_for(
        self, bot_id: BotId, buyer_telegram_id: int, movie_id: MovieId
    ) -> MoviePurchase | None:
        row = await self._session.scalar(
            select(_Pu)
            .where(
                _Pu.bot_id == bot_id,
                _Pu.buyer_telegram_id == buyer_telegram_id,
                _Pu.movie_id == movie_id,
                _Pu.status == PurchaseStatus.PENDING.value,
            )
            .with_for_update()
        )
        return _purchase(row) if row else None

    async def save(self, purchase: MoviePurchase) -> None:
        row = await self._session.get(_Pu, purchase.id)
        if row is None:
            raise LookupError("purchase does not exist")
        row.status = purchase.status.value
        row.external_id, row.pay_url = purchase.external_id, purchase.pay_url
        row.paid_at, row.access_code_id = purchase.paid_at, purchase.access_code_id
        await self._session.flush()

    async def sales(self, bot_id: BotId) -> SalesSummary:
        count, total = (
            await self._session.execute(
                select(func.count(), func.coalesce(func.sum(_Pu.amount), 0)).where(
                    _Pu.bot_id == bot_id, _Pu.status == PurchaseStatus.PAID.value
                )
            )
        ).one()
        return SalesSummary(paid=int(count), revenue=Money(int(total)))


class SqlPaymentAccountRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, bot_id: BotId) -> PaymentAccount | None:
        row = await self._session.get(_Pa, bot_id)
        if row is None:
            return None
        return PaymentAccount(
            bot_id=BotId(row.bot_id),
            api_key_ciphertext=row.api_key_ciphertext,
            key_fingerprint=row.key_fingerprint,
            updated_at=row.updated_at,
        )

    async def put(self, account: PaymentAccount) -> None:
        values = {
            "api_key_ciphertext": account.api_key_ciphertext,
            "key_fingerprint": account.key_fingerprint,
        }
        await self._session.execute(
            insert(_Pa)
            .values(bot_id=account.bot_id, **values)
            .on_conflict_do_update(
                index_elements=[_Pa.bot_id], set_={**values, "updated_at": func.now()}
            )
        )
        self._session.expire_all()  # a cached row would hide the upsert

    async def delete(self, bot_id: BotId) -> bool:
        result = await self._session.execute(delete(_Pa).where(_Pa.bot_id == bot_id))
        return bool(result.rowcount)  # type: ignore[attr-defined]  # CursorResult for DELETE


def _movie(row: MovieModel) -> Movie:
    return Movie(
        id=MovieId(row.id),
        bot_id=BotId(row.bot_id),
        code=row.code,
        title=row.title,
        file_id=row.file_id,
        media_kind=MediaKind(row.media_kind),
        price=Money(row.price) if row.price is not None else None,
        created_at=row.created_at,
        deleted_at=row.deleted_at,
    )


def _code(row: MovieAccessCodeModel) -> AccessCode:
    return AccessCode(
        id=AccessCodeId(row.id),
        bot_id=BotId(row.bot_id),
        movie_id=MovieId(row.movie_id),
        digest=row.digest,
        ciphertext=row.ciphertext,
        source=CodeSource(row.source),
        status=AccessCodeStatus(row.status),
        issued_to=row.issued_to,
        redeemed_by=row.redeemed_by,
        redeemed_at=row.redeemed_at,
        created_at=row.created_at,
    )


def _purchase(row: MoviePurchaseModel) -> MoviePurchase:
    return MoviePurchase(
        id=PurchaseId(row.id),
        bot_id=BotId(row.bot_id),
        movie_id=MovieId(row.movie_id),
        buyer_telegram_id=row.buyer_telegram_id,
        amount=Money(row.amount),
        status=PurchaseStatus(row.status),
        external_id=row.external_id,
        pay_url=row.pay_url,
        expires_at=row.expires_at,
        paid_at=row.paid_at,
        access_code_id=AccessCodeId(row.access_code_id) if row.access_code_id else None,
        created_at=row.created_at,
    )
