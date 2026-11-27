from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ebuilder.application.ports.repositories import DuplicateUserError
from ebuilder.domain.users.entities import TelegramUserId, User, UserId
from ebuilder.infrastructure.db.models import BalanceModel, UserModel

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, user_id: UserId) -> User | None:
        row = await self._session.get(UserModel, user_id)
        return _to_entity(row) if row else None

    async def get_by_telegram_id(self, telegram_id: TelegramUserId) -> User | None:
        row = await self._session.scalar(
            select(UserModel).where(UserModel.telegram_id == telegram_id)
        )
        return _to_entity(row) if row else None

    async def add(self, user: User) -> User:
        row = UserModel(
            telegram_id=user.telegram_id,
            first_name=user.first_name,
            username=user.username,
            language=user.language,
            is_banned=user.is_banned,
            referrer_id=user.referrer_id,
        )
        try:
            # Savepoint: two concurrent /start commands race here; the loser can re-read.
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
                # Every user has exactly one balance row, so the ledger can always UPDATE it.
                self._session.add(BalanceModel(user_id=row.id, amount=0))
                await self._session.flush()
        except IntegrityError as exc:
            if "uq_users_telegram_id" in str(exc.orig):
                raise DuplicateUserError(str(exc.orig)) from exc
            raise
        await self._session.refresh(row, ["created_at"])
        user.id = UserId(row.id)
        user.created_at = row.created_at
        return user

    async def save(self, user: User) -> None:
        if user.id is None:
            raise ValueError("cannot save a user that was never added")
        row = await self._session.get(UserModel, user.id)
        if row is None:
            raise LookupError(f"user {user.id} does not exist")
        row.first_name = user.first_name
        row.username = user.username
        row.language = user.language
        row.is_banned = user.is_banned
        row.referrer_id = user.referrer_id
        await self._session.flush()


def _to_entity(row: UserModel) -> User:
    return User(
        id=UserId(row.id),
        telegram_id=TelegramUserId(row.telegram_id),
        first_name=row.first_name,
        username=row.username,
        language=row.language,
        is_banned=row.is_banned,
        referrer_id=UserId(row.referrer_id) if row.referrer_id is not None else None,
        created_at=row.created_at,
    )
