"""add notification list query indexes

Revision ID: d1f4b8c7a203
Revises: 84d2f5a91c0b
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op


revision: str = "d1f4b8c7a203"
down_revision: Union[str, Sequence[str], None] = "84d2f5a91c0b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_notifications_user_created", "notifications", ["user_id", "created_at"])
    op.create_index("ix_notifications_user_read", "notifications", ["user_id", "is_read"])


def downgrade() -> None:
    op.drop_index("ix_notifications_user_read", table_name="notifications")
    op.drop_index("ix_notifications_user_created", table_name="notifications")
