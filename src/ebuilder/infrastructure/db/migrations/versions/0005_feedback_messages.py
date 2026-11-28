"""Feedback template: relayed messages, and blocking of tenant members.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-28 12:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tenant_members", sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_table(
        "feedback_messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("sender_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("sender_message_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("owner_message_id", sa.BigInteger(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'delivered', 'failed')",
            name=op.f("ck_feedback_messages_status_valid"),
        ),
        sa.CheckConstraint(
            "(status = 'delivered') = (owner_message_id IS NOT NULL)",
            name=op.f("ck_feedback_messages_owner_message_iff_delivered"),
        ),
        sa.CheckConstraint(
            "answered_at IS NULL OR status = 'delivered'",
            name=op.f("ck_feedback_messages_answered_only_if_delivered"),
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_feedback_messages_bot_id_bots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedback_messages")),
        sa.UniqueConstraint(
            "bot_id",
            "sender_telegram_id",
            "sender_message_id",
            name="uq_feedback_messages_sender_message",
        ),
    )
    op.create_index(
        "uq_feedback_messages_owner_message",
        "feedback_messages",
        ["bot_id", "owner_message_id"],
        unique=True,
        postgresql_where=sa.text("owner_message_id IS NOT NULL"),
    )
    op.create_index(
        "ix_feedback_messages_sender_recent",
        "feedback_messages",
        ["bot_id", "sender_telegram_id", "created_at"],
    )
    op.create_index(
        "ix_feedback_messages_bot_created", "feedback_messages", ["bot_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_table("feedback_messages")
    op.drop_column("tenant_members", "blocked_at")
