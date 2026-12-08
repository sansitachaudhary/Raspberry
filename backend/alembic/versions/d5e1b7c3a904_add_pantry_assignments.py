"""add pantry_assignments (attendant to pantry)

Revision ID: d5e1b7c3a904
Revises: 84d2f5a91c0b
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d5e1b7c3a904"
down_revision: Union[str, Sequence[str], None] = "84d2f5a91c0b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "pantry_assignments",
        sa.Column("assignment_id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("pantry_id", sa.Integer(), sa.ForeignKey("pantries.pantry_id", ondelete="CASCADE"), nullable=False),
        sa.Column("assigned_by", sa.Integer(), sa.ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("user_id", "pantry_id", name="uq_pantry_assignment_user_pantry"),
    )
    op.create_index("ix_pantry_assignments_user_id", "pantry_assignments", ["user_id"])
    op.create_index("ix_pantry_assignments_pantry_id", "pantry_assignments", ["pantry_id"])


def downgrade() -> None:
    op.drop_index("ix_pantry_assignments_pantry_id", table_name="pantry_assignments")
    op.drop_index("ix_pantry_assignments_user_id", table_name="pantry_assignments")
    op.drop_table("pantry_assignments")
