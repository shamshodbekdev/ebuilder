"""SQLAlchemy ORM models (persistence schema).

These classes are kept separate from domain entities: repositories map between the two, so
the domain never depends on SQLAlchemy. Business invariants that the database can enforce are
declared here as well (CHECK, UNIQUE, FK), as a second line of defence behind the domain.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    MetaData,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint names keep Alembic migrations stable and readable.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {  # noqa: RUF012  # SQLAlchemy reads this class attribute
        datetime: DateTime(timezone=True),
        uuid.UUID: PG_UUID(as_uuid=True),
    }


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class UserModel(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    first_name: Mapped[str] = mapped_column(String(128))
    username: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(8), server_default="uz")
    is_banned: Mapped[bool] = mapped_column(server_default=text("false"))
    referrer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (CheckConstraint("telegram_id > 0", name="telegram_id_positive"),)


class BalanceModel(Base):
    """Balance projection of the ledger; one row per user, created together with the user."""

    __tablename__ = "balances"

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    amount: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    __table_args__ = (CheckConstraint("amount >= 0", name="amount_non_negative"),)


class BotModel(TimestampMixin, Base):
    __tablename__ = "bots"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    telegram_bot_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[str] = mapped_column(String(32))
    template_code: Mapped[str] = mapped_column(String(50))
    token_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    token_fingerprint: Mapped[str] = mapped_column(String(16))
    webhook_id: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16))
    paid_until: Mapped[datetime]

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'disabled', 'deleted')",
            name="status_valid",
        ),
        # A Telegram bot can be attached to the platform only once at a time; deleted rows
        # are kept for history and must not block re-registration.
        Index(
            "uq_bots_telegram_bot_id_live",
            "telegram_bot_id",
            unique=True,
            postgresql_where=text("status <> 'deleted'"),
        ),
        # Subscription-expiry job scans active bots by paid_until.
        Index(
            "ix_bots_paid_until_active",
            "paid_until",
            postgresql_where=text("status = 'active'"),
        ),
    )


class DepositModel(TimestampMixin, Base):
    __tablename__ = "deposits"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    provider: Mapped[str] = mapped_column(String(16))
    amount: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    external_id: Mapped[str | None] = mapped_column(String(128))
    expires_at: Mapped[datetime]
    paid_at: Mapped[datetime | None]
    failure_reason: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed', 'expired')", name="status_valid"
        ),
        CheckConstraint("provider IN ('checkout', 'humo')", name="provider_valid"),
        CheckConstraint(
            "(status = 'succeeded') = (paid_at IS NOT NULL)", name="paid_at_iff_succeeded"
        ),
        # A provider transaction can only ever settle one deposit (replay protection).
        UniqueConstraint("provider", "external_id", name="uq_deposits_provider_external_id"),
        Index(
            "ix_deposits_pending_expiry",
            "expires_at",
            postgresql_where=text("status = 'pending'"),
        ),
        # HUMO transfers are matched by amount alone, so no two open HUMO deposits may share
        # an amount. This index is what makes the unique-amount scheme safe under concurrency.
        Index(
            "uq_deposits_humo_pending_amount",
            "amount",
            unique=True,
            postgresql_where=text("provider = 'humo' AND status = 'pending'"),
        ),
    )


class TransactionModel(Base):
    """Append-only ledger. Rows are never updated or deleted."""

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"))
    amount: Mapped[int] = mapped_column(BigInteger)
    balance_after: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str] = mapped_column(String(255), server_default="")
    deposit_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("deposits.id", ondelete="RESTRICT")
    )
    bot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bots.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        CheckConstraint("amount <> 0", name="amount_non_zero"),
        CheckConstraint("balance_after >= 0", name="balance_after_non_negative"),
        # Statement history for a user, newest first.
        Index("ix_transactions_user_id_id", "user_id", "id"),
        # A deposit can produce at most one ledger entry.
        Index(
            "uq_transactions_deposit_id",
            "deposit_id",
            unique=True,
            postgresql_where=text("deposit_id IS NOT NULL"),
        ),
    )


class TenantMemberModel(Base):
    """End users of tenant bots. Deleted together with their bot's row (never in practice:
    bots are soft-deleted), so referral history survives a bot being suspended."""

    __tablename__ = "tenant_members"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    telegram_user_id: Mapped[int] = mapped_column(BigInteger)
    first_name: Mapped[str] = mapped_column(String(128))
    username: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str] = mapped_column(String(8), server_default="uz")
    referrer_telegram_id: Mapped[int | None] = mapped_column(BigInteger)
    joined_at: Mapped[datetime] = mapped_column(server_default=func.now())
    blocked_at: Mapped[datetime | None]

    __table_args__ = (
        UniqueConstraint("bot_id", "telegram_user_id", name="uq_tenant_members_bot_user"),
        CheckConstraint(
            "referrer_telegram_id IS NULL OR referrer_telegram_id <> telegram_user_id",
            name="no_self_referral",
        ),
        # Referral counts and the leaderboard group by referrer within a bot.
        Index(
            "ix_tenant_members_bot_referrer",
            "bot_id",
            "referrer_telegram_id",
            postgresql_where=text("referrer_telegram_id IS NOT NULL"),
        ),
        Index("ix_tenant_members_bot_joined", "bot_id", "joined_at"),
    )


class FeedbackMessageModel(TimestampMixin, Base):
    """Messages relayed from a tenant bot's users to its owner (feedback template)."""

    __tablename__ = "feedback_messages"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    bot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"))
    sender_telegram_id: Mapped[int] = mapped_column(BigInteger)
    sender_message_id: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16))
    owner_message_id: Mapped[int | None] = mapped_column(BigInteger)
    answered_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'delivered', 'failed')", name="status_valid"),
        CheckConstraint(
            "(status = 'delivered') = (owner_message_id IS NOT NULL)",
            name="owner_message_iff_delivered",
        ),
        CheckConstraint(
            "answered_at IS NULL OR status = 'delivered'", name="answered_only_if_delivered"
        ),
        # A redelivered Telegram update must not relay the same message twice.
        UniqueConstraint(
            "bot_id",
            "sender_telegram_id",
            "sender_message_id",
            name="uq_feedback_messages_sender_message",
        ),
        # Owner replies are resolved by the relayed copy's message id within one bot.
        Index(
            "uq_feedback_messages_owner_message",
            "bot_id",
            "owner_message_id",
            unique=True,
            postgresql_where=text("owner_message_id IS NOT NULL"),
        ),
        # The per-sender spam window.
        Index("ix_feedback_messages_sender_recent", "bot_id", "sender_telegram_id", "created_at"),
        Index("ix_feedback_messages_bot_created", "bot_id", "created_at"),
    )
