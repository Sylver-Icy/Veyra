"""Persist PvP stakes and their terminal outcomes."""

from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pvp_wagers",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("challenger_id", sa.BigInteger(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("bet", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("winner_id", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["challenger_id"], ["wallet.user_id"]),
        sa.ForeignKeyConstraint(["target_id"], ["wallet.user_id"]),
        sa.CheckConstraint("challenger_id <> target_id", name="pvp_wagers_different_players_check"),
        sa.CheckConstraint("bet > 0", name="pvp_wagers_positive_bet_check"),
        sa.CheckConstraint("status IN ('active', 'settled', 'refunded')", name="pvp_wagers_status_check"),
        sa.CheckConstraint("winner_id IN (challenger_id, target_id)", name="pvp_wagers_winner_check"),
    )
    op.create_index("ix_pvp_wagers_active_expiry", "pvp_wagers", ["expires_at"],
                    postgresql_where=sa.text("status = 'active'"))


def downgrade() -> None:
    # A rollback must put outstanding escrow back before removing the ledger.
    op.execute("LOCK TABLE pvp_wagers IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        UPDATE wallet
        SET gold = wallet.gold + refunds.amount
        FROM (
            SELECT user_id, sum(bet) AS amount
            FROM pvp_wagers
            CROSS JOIN LATERAL (VALUES (challenger_id), (target_id)) AS players(user_id)
            WHERE status = 'active'
            GROUP BY user_id
        ) AS refunds
        WHERE wallet.user_id = refunds.user_id
    """)
    op.drop_table("pvp_wagers")
