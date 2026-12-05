"""add avatar fields to users

Revision ID: 036cc075c39f
Revises: d0e1f2a3b4c5
Create Date: 2026-12-05 21:53:41.361736

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '036cc075c39f'
down_revision: Union[str, Sequence[str], None] = 'd0e1f2a3b4c5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('users', sa.Column('avatar_url', sa.String(length=2048), nullable=True))
    op.add_column('users', sa.Column('avatar_source', sa.String(length=32), nullable=True))
    op.add_column('users', sa.Column('avatar_updated_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'avatar_updated_at')
    op.drop_column('users', 'avatar_source')
    op.drop_column('users', 'avatar_url')
