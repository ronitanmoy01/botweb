"""Add moderation_note and is_hidden to reviews and comments

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-12-04

"""

from alembic import op
import sqlalchemy as sa

revision = "d0e1f2a3b4c5"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column("moderation_note", sa.String(500), server_default="", nullable=False))
    op.add_column("reviews", sa.Column("is_hidden", sa.Boolean(), server_default="0", nullable=False))
    op.add_column("comments", sa.Column("moderation_note", sa.String(500), server_default="", nullable=False))
    op.add_column("comments", sa.Column("is_hidden", sa.Boolean(), server_default="0", nullable=False))


def downgrade() -> None:
    op.drop_column("comments", "is_hidden")
    op.drop_column("comments", "moderation_note")
    op.drop_column("reviews", "is_hidden")
    op.drop_column("reviews", "moderation_note")
