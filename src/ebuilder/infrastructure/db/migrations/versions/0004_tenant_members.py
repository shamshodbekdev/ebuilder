"""Tenant bot members (end users) with referral attribution.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-28 00:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenant_members",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("first_name", sa.String(length=128), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("language", sa.String(length=8), server_default="uz", nullable=False),
        sa.Column("referrer_telegram_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "referrer_telegram_id IS NULL OR referrer_telegram_id <> telegram_user_id",
            name=op.f("ck_tenant_members_no_self_referral"),
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_tenant_members_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_members")),
        sa.UniqueConstraint("bot_id", "telegram_user_id", name="uq_tenant_members_bot_user"),
    )
    op.create_index(
        "ix_tenant_members_bot_referrer",
        "tenant_members",
        ["bot_id", "referrer_telegram_id"],
        postgresql_where=sa.text("referrer_telegram_id IS NOT NULL"),
    )
    op.create_index("ix_tenant_members_bot_joined", "tenant_members", ["bot_id", "joined_at"])


def downgrade() -> None:
    op.drop_index("ix_tenant_members_bot_joined", table_name="tenant_members")
    op.drop_index("ix_tenant_members_bot_referrer", table_name="tenant_members")
    op.drop_table("tenant_members")
