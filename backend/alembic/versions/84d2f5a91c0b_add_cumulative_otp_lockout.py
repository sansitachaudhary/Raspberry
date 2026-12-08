"""add cumulative student OTP lockout state

Revision ID: 84d2f5a91c0b
Revises: a8d4c2e7f913
Create Date: 2026-12-06
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "84d2f5a91c0b"
down_revision: Union[str, Sequence[str], None] = "a8d4c2e7f913"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "students",
        sa.Column("email_otp_failed_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("students", sa.Column("email_otp_locked_until", sa.DateTime(timezone=True), nullable=True))
    # Preserve failures recorded on old per-code rows when moving to the
    # account-level counter, including failures from codes already resent.
    op.execute(
        sa.text(
            "UPDATE students SET email_otp_failed_attempts = "
            "(SELECT COALESCE(SUM(attempts), 0) FROM email_otps WHERE email_otps.user_id = students.user_id)"
        )
    )
    # A legacy document approval may have set the shared status to verified.
    # Option A requires email verification for access, so normalize those rows.
    op.execute(
        sa.text(
            "UPDATE students SET verification_status = 'pending', verification_method = NULL, "
            "verified_at = NULL, verification_valid_until = NULL, review_notes = NULL "
            "WHERE institutional_email_verified = false AND verification_method = 'id_card' "
            "AND verification_status IN ('verified', 'under_review', 'rejected')"
        )
    )


def downgrade() -> None:
    op.drop_column("students", "email_otp_locked_until")
    op.drop_column("students", "email_otp_failed_attempts")
