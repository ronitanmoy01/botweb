"""add message reactions and event outbox

Revision ID: e2d4c8f7a1b3e5d9
Revises: f81e9a2b6c4d5
Create Date: 2026-12-15 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2d4c8f7a1b3e5d9'
down_revision: Union[str, Sequence[str], None] = 'f81e9a2b6c4d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('message_reactions',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('message_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('emoji', sa.String(length=8), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('message_id', 'user_id', 'emoji', name='uq_message_reaction')
    )
    op.create_index(op.f('ix_message_reactions_message_id'), 'message_reactions', ['message_id'], unique=False)
    op.create_index(op.f('ix_message_reactions_user_id'), 'message_reactions', ['user_id'], unique=False)

    op.create_table('message_events',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('dedupe_key', sa.String(length=191), nullable=False),
    sa.Column('recipient_id', sa.Uuid(), nullable=False),
    sa.Column('conversation_id', sa.Uuid(), nullable=True),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['recipient_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_message_events_dedupe_key'), 'message_events', ['dedupe_key'], unique=True)
    op.create_index(op.f('ix_message_events_recipient_id'), 'message_events', ['recipient_id'], unique=False)
    op.create_index('ix_message_events_recipient_id_id', 'message_events', ['recipient_id', 'id'], unique=False)
    op.create_index(op.f('ix_message_events_created_at'), 'message_events', ['created_at'], unique=False)

    # New columns on messages
    op.add_column(
        "messages",
        sa.Column(
            "reply_to_message_id",
            sa.Uuid(),
            sa.ForeignKey("messages.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("messages", sa.Column("edited_at", sa.DateTime(), nullable=True))
    op.add_column("messages", sa.Column("deleted_for_all_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('messages', 'deleted_for_all_at')
    op.drop_column('messages', 'edited_at')
    op.drop_column('messages', 'reply_to_message_id')

    op.drop_index(op.f('ix_message_events_created_at'), table_name='message_events')
    op.drop_index('ix_message_events_recipient_id_id', table_name='message_events')
    op.drop_index(op.f('ix_message_events_recipient_id'), table_name='message_events')
    op.drop_index(op.f('ix_message_events_dedupe_key'), table_name='message_events')
    op.drop_table('message_events')

    op.drop_index(op.f('ix_message_reactions_user_id'), table_name='message_reactions')
    op.drop_index(op.f('ix_message_reactions_message_id'), table_name='message_reactions')
    op.drop_table('message_reactions')
