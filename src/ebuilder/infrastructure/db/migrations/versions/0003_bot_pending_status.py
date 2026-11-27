"""Allow the 'pending' bot status used while a bot is being provisioned.

A pending row reserves the Telegram bot id (via the partial unique index on live bots) before
its webhook is registered, so two concurrent attach attempts can never both reach Telegram.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-27 22:30:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD = "status IN ('active', 'suspended', 'disabled', 'deleted')"
_NEW = "status IN ('pending', 'active', 'suspended', 'disabled', 'deleted')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_bots_status_valid"), "bots", type_="check")
    op.create_check_constraint(op.f("ck_bots_status_valid"), "bots", _NEW)


def downgrade() -> None:
    # Pending rows are abandoned reservations by definition; drop them before narrowing.
    op.execute("UPDATE bots SET status = 'deleted' WHERE status = 'pending'")
    op.drop_constraint(op.f("ck_bots_status_valid"), "bots", type_="check")
    op.create_check_constraint(op.f("ck_bots_status_valid"), "bots", _OLD)
