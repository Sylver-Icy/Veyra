"""Create initial Veyra schema

Revision ID: 0001
Revises:
Create Date: 2026-12-09 16:18:00.352333

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'daily',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('last_number_game', sa.TIMESTAMP(), nullable=True),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'items',
        sa.Column('item_id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('item_name', sa.String(), nullable=False),
        sa.Column('item_description', sa.String(), nullable=False),
        sa.Column('item_type', sa.String(), server_default='item', nullable=False),
        sa.Column('item_rarity', sa.String(), nullable=False),
        sa.Column('item_icon', sa.String(), nullable=True),
        sa.Column('item_durability', sa.Integer(), nullable=True),
        sa.Column('item_price', sa.Integer(), nullable=True),
        sa.Column('item_usable', sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint('item_id'),
        sa.UniqueConstraint('item_name'),
    )
    op.create_table(
        'lottery_entries',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('tickets', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('ticket_price', sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'upgrade_definitions',
        sa.Column('upgrade_name', sa.String(length=50), nullable=False),
        sa.Column('level', sa.Integer(), nullable=False),
        sa.Column('cost', sa.Integer(), nullable=False),
        sa.Column('effect_description', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('upgrade_name', 'level'),
    )
    op.create_table(
        'users',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('user_name', sa.String(length=40), nullable=False),
        sa.Column('exp', sa.Integer(), nullable=True),
        sa.Column('level', sa.SmallInteger(), nullable=True),
        sa.Column('joined', sa.TIMESTAMP(), nullable=False),
        sa.Column('starter_given', sa.Boolean(), nullable=False),
        sa.Column('energy', sa.Integer(), nullable=True),
        sa.Column('tutorial_state', sa.Integer(), nullable=True),
        sa.Column('campaign_stage', sa.Integer(), nullable=True),
        sa.Column('starter_loan_given', sa.Boolean(), nullable=False),
        sa.Column('notif', sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'battle_loadout',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('weapon', sa.String(length=50), nullable=True),
        sa.Column('spell', sa.String(length=50), nullable=True),
        sa.Column('win_streak', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'battle_queue',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('min_bet', sa.Integer(), nullable=False),
        sa.Column('max_bet', sa.Integer(), nullable=False),
        sa.Column('score', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('now()'), nullable=True),
        sa.CheckConstraint('max_bet >= min_bet', name='battle_queue_max_bet_check'),
        sa.CheckConstraint('min_bet > 0', name='battle_queue_min_bet_check'),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_index('idx_battle_queue_bet_range', 'battle_queue', ['min_bet', 'max_bet'], unique=False)
    op.create_table(
        'friendship',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('friendship_exp', sa.Integer(), nullable=True),
        sa.Column('daily_exp', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'game_events',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('event_type', sa.String(length=100), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('event_data', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_game_events_user_created_at', 'game_events', ['user_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_game_events_user_id'), 'game_events', ['user_id'], unique=False)
    op.create_table(
        'inventory',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('item_quantity', sa.Integer(), nullable=True),
        sa.Column('item_durability', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['item_id'], ['items.item_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id', 'item_id'),
    )
    op.create_table(
        'invites',
        sa.Column('inviter_id', sa.BigInteger(), nullable=False),
        sa.Column('invited_id', sa.BigInteger(), nullable=False),
        sa.Column('rewarded', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(), server_default=sa.text('now()'), nullable=True),
        sa.ForeignKeyConstraint(['inviter_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('inviter_id', 'invited_id'),
        sa.UniqueConstraint('invited_id'),
    )
    op.create_table(
        'loans',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('loan_pack_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(), nullable=False),
        sa.Column('issued_at', sa.TIMESTAMP(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('due_date', sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column('paid_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('defaulted_at', sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('due_reminder_sent', sa.Boolean(), nullable=False),
        sa.CheckConstraint('NOT (paid_at IS NOT NULL AND defaulted_at IS NOT NULL)', name='loans_paid_or_defaulted_check'),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_loans_due_date'), 'loans', ['due_date'], unique=False)
    op.create_index(op.f('ix_loans_user_id'), 'loans', ['user_id'], unique=False)
    op.create_table(
        'marketplace',
        sa.Column('listing_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=True),
        sa.Column('item_id', sa.Integer(), nullable=True),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('price', sa.Integer(), nullable=False),
        sa.Column('days_since_posted', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['item_id'], ['items.item_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('listing_id'),
    )
    op.create_table(
        'quests',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('quest_id', sa.String(length=100), nullable=False),
        sa.Column('progress', sa.Integer(), nullable=False),
        sa.Column('target', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.TIMESTAMP(), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.TIMESTAMP(), nullable=False),
        sa.Column('completed', sa.Boolean(), nullable=False),
        sa.Column('completed_at', sa.TIMESTAMP(), nullable=True),
        sa.Column('rewards_claimed', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_user_quest_active', 'quests', ['user_id', 'completed'], unique=False)
    op.create_index(op.f('ix_quests_user_id'), 'quests', ['user_id'], unique=False)
    op.create_table(
        'shop_daily',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('shop_type', sa.String(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('price', sa.Integer(), nullable=False),
        sa.Column('is_bonus', sa.Boolean(), nullable=True),
        sa.Column('date', sa.Date(), nullable=False),
        sa.CheckConstraint("shop_type IN ('sell', 'buyback')", name='shop_type_valid'),
        sa.ForeignKeyConstraint(['item_id'], ['items.item_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('date', 'item_id', name='unique_daily_item_no_dupe'),
    )
    op.create_table(
        'user_effects',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('effect_name', sa.Text(), nullable=False),
        sa.Column('strain', sa.Integer(), nullable=False),
        sa.Column('expire_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id', 'effect_name'),
    )
    op.create_index(op.f('ix_user_effects_user_id'), 'user_effects', ['user_id'], unique=False)
    op.create_table(
        'user_stats',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('battles_won', sa.Integer(), nullable=True),
        sa.Column('races_won', sa.Integer(), nullable=True),
        sa.Column('longest_quest_streak', sa.Integer(), nullable=True),
        sa.Column('weekly_rank1_count', sa.Integer(), nullable=True),
        sa.Column('biggest_lottery_win', sa.Integer(), nullable=True),
        sa.Column('updated_at', sa.TIMESTAMP(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )
    op.create_table(
        'user_upgrades',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('upgrade_name', sa.String(length=50), nullable=False),
        sa.Column('level', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ['upgrade_name', 'level'],
            ['upgrade_definitions.upgrade_name', 'upgrade_definitions.level'],
        ),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id', 'upgrade_name'),
    )
    op.create_table(
        'wallet',
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('gold', sa.Integer(), nullable=True),
        sa.Column('chip', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('wallet')
    op.drop_table('user_upgrades')
    op.drop_table('user_stats')
    op.drop_index(op.f('ix_user_effects_user_id'), table_name='user_effects')
    op.drop_table('user_effects')
    op.drop_table('shop_daily')
    op.drop_index(op.f('ix_quests_user_id'), table_name='quests')
    op.drop_index('idx_user_quest_active', table_name='quests')
    op.drop_table('quests')
    op.drop_table('marketplace')
    op.drop_index(op.f('ix_loans_user_id'), table_name='loans')
    op.drop_index(op.f('ix_loans_due_date'), table_name='loans')
    op.drop_table('loans')
    op.drop_table('invites')
    op.drop_table('inventory')
    op.drop_index(op.f('ix_game_events_user_id'), table_name='game_events')
    op.drop_index('idx_game_events_user_created_at', table_name='game_events')
    op.drop_table('game_events')
    op.drop_table('friendship')
    op.drop_index('idx_battle_queue_bet_range', table_name='battle_queue')
    op.drop_table('battle_queue')
    op.drop_table('battle_loadout')
    op.drop_table('users')
    op.drop_table('upgrade_definitions')
    op.drop_table('lottery_entries')
    op.drop_table('items')
    op.drop_table('daily')
