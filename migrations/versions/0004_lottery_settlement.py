"""Persist lottery payouts and per-server result delivery."""

from alembic import op
import sqlalchemy as sa


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("lottery_rounds", sa.Column("winner_id", sa.BigInteger(), nullable=True))
    op.add_column("lottery_rounds", sa.Column("winning_ticket", sa.Integer(), nullable=True))
    op.add_column("lottery_rounds", sa.Column("prize_pool", sa.BigInteger(), nullable=True))
    op.add_column("lottery_rounds", sa.Column("settled_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.drop_constraint("lottery_rounds_status_check", "lottery_rounds", type_="check")
    op.create_check_constraint(
        "lottery_rounds_status_check",
        "lottery_rounds",
        "status IN ('open', 'closed', 'cleared', 'settled', 'needs_review')",
    )
    op.create_check_constraint(
        "lottery_rounds_outcome_check",
        "lottery_rounds",
        """
            (status = 'settled' AND settled_at IS NOT NULL AND prize_pool IS NOT NULL AND (
                    (winner_id IS NULL AND winning_ticket IS NULL AND prize_pool = 0)
                    OR (winner_id IS NOT NULL AND winning_ticket IS NOT NULL AND prize_pool > 0)
                )) OR (
                    status <> 'settled' AND settled_at IS NULL AND prize_pool IS NULL
                    AND winner_id IS NULL AND winning_ticket IS NULL
                )
        """,
    )

    # Before this revision, a closed round could already have paid its winner
    # while its entries still awaited cleanup. Keep those tickets for review.
    op.execute("""
        UPDATE lottery_rounds
        SET status = 'needs_review'
        WHERE status = 'closed' AND EXISTS (
            SELECT 1
            FROM lottery_entries
            WHERE lottery_entries.round_id = lottery_rounds.id
                AND tickets NOT IN ('[]'::jsonb, 'null'::jsonb)
        )
    """)
    op.create_table(
        "lottery_announcements",
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("lease_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("round_id", "guild_id"),
        sa.ForeignKeyConstraint(
            ["round_id"], ["lottery_rounds.id"],
            name="lottery_announcements_round_id_fkey", ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE lottery_rounds, lottery_entries, lottery_announcements IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM lottery_announcements WHERE message_id IS NULL) THEN
                RAISE EXCEPTION 'Cannot downgrade with pending lottery announcements';
            END IF;
            IF EXISTS (
                SELECT 1 FROM lottery_entries
                JOIN lottery_rounds ON lottery_rounds.id = lottery_entries.round_id
                WHERE lottery_rounds.status = 'needs_review'
                    AND tickets NOT IN ('[]'::jsonb, 'null'::jsonb)
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade with lottery tickets awaiting payout review';
            END IF;
        END;
        $$
    """)
    op.drop_table("lottery_announcements")
    op.drop_constraint("lottery_rounds_outcome_check", "lottery_rounds", type_="check")
    op.execute("UPDATE lottery_rounds SET status = 'cleared' WHERE status = 'settled'")
    op.execute("UPDATE lottery_rounds SET status = 'closed' WHERE status = 'needs_review'")
    op.drop_constraint("lottery_rounds_status_check", "lottery_rounds", type_="check")
    op.create_check_constraint(
        "lottery_rounds_status_check",
        "lottery_rounds",
        "status IN ('open', 'closed', 'cleared')",
    )
    op.drop_column("lottery_rounds", "settled_at")
    op.drop_column("lottery_rounds", "prize_pool")
    op.drop_column("lottery_rounds", "winning_ticket")
    op.drop_column("lottery_rounds", "winner_id")
