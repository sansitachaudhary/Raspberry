"""add receipt sequence number and order ready_at

Receipts get a gap-free sequence number (RCPT-000001, RCPT-000002, ...).
Orders record when the pantry marked them ready for pickup.

Revision ID: a8d4c2e7f913
Revises: c3f1a9d2b6e8
Create Date: 2026-12-07 23:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a8d4c2e7f913'
down_revision: Union[str, Sequence[str], None] = 'c3f1a9d2b6e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('orders', sa.Column('ready_at', sa.DateTime(timezone=True), nullable=True))

    op.add_column('receipts', sa.Column('sequence_number', sa.Integer(), nullable=True))
    # Number any receipts that already exist in the order they were issued.
    op.execute(
        """
        UPDATE receipts r
        SET sequence_number = numbered.n
        FROM (
            SELECT receipt_id, ROW_NUMBER() OVER (ORDER BY issued_at, receipt_id) AS n
            FROM receipts
        ) AS numbered
        WHERE r.receipt_id = numbered.receipt_id
        """
    )
    op.alter_column('receipts', 'sequence_number', nullable=False)
    op.create_unique_constraint('receipts_sequence_number_key', 'receipts', ['sequence_number'])
    op.create_check_constraint('ck_receipt_sequence_positive', 'receipts', 'sequence_number > 0')


def downgrade() -> None:
    op.drop_constraint('ck_receipt_sequence_positive', 'receipts', type_='check')
    op.drop_constraint('receipts_sequence_number_key', 'receipts', type_='unique')
    op.drop_column('receipts', 'sequence_number')
    op.drop_column('orders', 'ready_at')
