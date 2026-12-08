"""merge attendant assignments and notifications

Revision ID: c6fcc08b44e3
Revises: d5e1b7c3a904, f5a8c1d9e702
Create Date: 2026-12-08 18:51:29.230471

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c6fcc08b44e3'
down_revision: Union[str, Sequence[str], None] = ('d5e1b7c3a904', 'f5a8c1d9e702')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
