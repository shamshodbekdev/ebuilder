"""Unique amount among pending HUMO deposits.

HUMO notifications identify a transfer only by amount and card, so the amount must be unique
among open HUMO deposits for matching to be unambiguous.

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-27 21:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_deposits_humo_pending_amount",
        "deposits",
        ["amount"],
        unique=True,
        postgresql_where=sa.text("provider = 'humo' AND status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("uq_deposits_humo_pending_amount", table_name="deposits")
