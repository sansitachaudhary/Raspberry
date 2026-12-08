"""harden notification event idempotency and timestamps

Revision ID: e3a7c9d1b205
Revises: d1f4b8c7a203
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e3a7c9d1b205"
down_revision: Union[str, Sequence[str], None] = "d1f4b8c7a203"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("event_key", sa.String(length=255), nullable=True))
    op.execute("UPDATE notifications SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL")
    op.alter_column(
        "notifications",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )
    op.create_index("uq_notifications_event_key", "notifications", ["event_key"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_notifications_event_key", table_name="notifications")
    op.drop_column("notifications", "event_key")
    op.alter_column(
        "notifications",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
        server_default=sa.text("now()"),
    )
