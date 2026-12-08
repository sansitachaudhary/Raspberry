"""add university-scoped analytics admin assignments

Revision ID: f5a8c1d9e702
Revises: e3a7c9d1b205
Create Date: 2026-12-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f5a8c1d9e702"
down_revision: Union[str, Sequence[str], None] = "e3a7c9d1b205"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "admin_university_assignments",
        sa.Column("admin_user_id", sa.Integer(), nullable=False),
        sa.Column("university_id", sa.Integer(), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["admin_user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["university_id"], ["universities.university_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("admin_user_id", "university_id", name="pk_admin_university_assignments"),
    )
    op.create_index(
        "ix_admin_university_assignments_university_id",
        "admin_university_assignments",
        ["university_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_admin_university_assignments_university_id", table_name="admin_university_assignments")
    op.drop_table("admin_university_assignments")
