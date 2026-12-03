"""Add note to points_ledger and drop users.points_lifetime

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a4
Create Date: 2026-12-04

"""

from alembic import op
import sqlalchemy as sa

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("points_ledger", sa.Column("note", sa.String(255), server_default="", nullable=False))
    with op.batch_alter_table("users") as batch:
        batch.drop_column("points_lifetime")


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("points_lifetime", sa.Integer(), server_default="0", nullable=False))
    op.drop_column("points_ledger", "note")
