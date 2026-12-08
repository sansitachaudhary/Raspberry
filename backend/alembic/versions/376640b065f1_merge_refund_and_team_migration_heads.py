"""merge refund and team migration heads

Revision ID: 376640b065f1
Revises: 264700304f5e, c6fcc08b44e3
Create Date: 2026-12-08 23:39:43.564113

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '376640b065f1'
down_revision: Union[str, Sequence[str], None] = ('264700304f5e', 'c6fcc08b44e3')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
