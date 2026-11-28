"""Movie-code template: movies, one-time access codes, purchases, owners' Checkout shops.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-28 07:17:33
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "movies",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("code", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("file_id", sa.String(length=255), nullable=False),
        sa.Column("media_kind", sa.String(length=16), nullable=False),
        sa.Column("price", sa.BigInteger(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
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
            "media_kind IN ('video', 'document')", name=op.f("ck_movies_media_kind_valid")
        ),
        sa.CheckConstraint("code > 0", name=op.f("ck_movies_code_positive")),
        sa.CheckConstraint("price IS NULL OR price > 0", name=op.f("ck_movies_price_positive")),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_movies_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_movies")),
        sa.UniqueConstraint("bot_id", "code", name="uq_movies_bot_code"),
    )
    op.create_index(
        "ix_movies_bot_available",
        "movies",
        ["bot_id", "id"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "tenant_payment_accounts",
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("provider", sa.String(length=16), server_default="checkout", nullable=False),
        sa.Column("api_key_ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("key_fingerprint", sa.String(length=16), nullable=False),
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
            "provider IN ('checkout')", name=op.f("ck_tenant_payment_accounts_provider_valid")
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_tenant_payment_accounts_bot_id_bots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("bot_id", name=op.f("pk_tenant_payment_accounts")),
    )
    op.create_table(
        "movie_access_codes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("movie_id", sa.BigInteger(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("issued_to", sa.BigInteger(), nullable=True),
        sa.Column("redeemed_by", sa.BigInteger(), nullable=True),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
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
            "(status = 'redeemed') = (redeemed_by IS NOT NULL AND redeemed_at IS NOT NULL)",
            name=op.f("ck_movie_access_codes_redeemed_iff_redeemer"),
        ),
        sa.CheckConstraint(
            "source IN ('admin', 'purchase')", name=op.f("ck_movie_access_codes_source_valid")
        ),
        sa.CheckConstraint(
            "status IN ('issued', 'redeemed', 'revoked')",
            name=op.f("ck_movie_access_codes_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"],
            ["bots.id"],
            name=op.f("fk_movie_access_codes_bot_id_bots"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["movie_id"],
            ["movies.id"],
            name=op.f("fk_movie_access_codes_movie_id_movies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_movie_access_codes")),
        sa.UniqueConstraint("bot_id", "digest", name="uq_movie_access_codes_bot_digest"),
    )
    op.create_index(
        "ix_movie_access_codes_movie_redeemer",
        "movie_access_codes",
        ["movie_id", "redeemed_by"],
        unique=False,
    )
    op.create_table(
        "movie_purchases",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("movie_id", sa.BigInteger(), nullable=False),
        sa.Column("buyer_telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("pay_url", sa.String(length=512), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("access_code_id", sa.BigInteger(), nullable=True),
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
            "(status = 'paid') = (paid_at IS NOT NULL AND access_code_id IS NOT NULL)",
            name=op.f("ck_movie_purchases_paid_iff_code"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'paid', 'failed', 'expired')",
            name=op.f("ck_movie_purchases_status_valid"),
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_movie_purchases_amount_positive")),
        sa.ForeignKeyConstraint(
            ["access_code_id"],
            ["movie_access_codes.id"],
            name=op.f("fk_movie_purchases_access_code_id_movie_access_codes"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bot_id"], ["bots.id"], name=op.f("fk_movie_purchases_bot_id_bots"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["movie_id"],
            ["movies.id"],
            name=op.f("fk_movie_purchases_movie_id_movies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_movie_purchases")),
        sa.UniqueConstraint("access_code_id", name="uq_movie_purchases_access_code_id"),
        sa.UniqueConstraint("external_id", name="uq_movie_purchases_external_id"),
    )
    op.create_index(
        "ix_movie_purchases_bot_status", "movie_purchases", ["bot_id", "status"], unique=False
    )
    op.create_index(
        "uq_movie_purchases_pending",
        "movie_purchases",
        ["bot_id", "buyer_telegram_id", "movie_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_movie_purchases_pending",
        table_name="movie_purchases",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_index("ix_movie_purchases_bot_status", table_name="movie_purchases")
    op.drop_table("movie_purchases")
    op.drop_index("ix_movie_access_codes_movie_redeemer", table_name="movie_access_codes")
    op.drop_table("movie_access_codes")
    op.drop_table("tenant_payment_accounts")
    op.drop_index(
        "ix_movies_bot_available",
        table_name="movies",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_table("movies")
