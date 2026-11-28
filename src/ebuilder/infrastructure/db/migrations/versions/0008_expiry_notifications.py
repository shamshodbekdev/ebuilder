"""Notification kinds for subscription expiry and the admin's daily summary.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-28 18:10:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAME = "ck_notifications_kind_valid"


def upgrade() -> None:
    op.drop_constraint(op.f(_NAME), "notifications", type_="check")
    op.create_check_constraint(
        op.f(_NAME),
        "notifications",
        "kind IN ('deposit_credited', 'bot_suspended', 'daily_summary')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind IN ('bot_suspended', 'daily_summary')")
    op.drop_constraint(op.f(_NAME), "notifications", type_="check")
    op.create_check_constraint(op.f(_NAME), "notifications", "kind IN ('deposit_credited')")
