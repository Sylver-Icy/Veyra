"""Add persistent lottery rounds and scope ticket entries to each round."""

from alembic import op
import sqlalchemy as sa


revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lottery_rounds",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("cutoff", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("ticket_price", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="open"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cutoff"),
        sa.CheckConstraint("ticket_price > 0", name="lottery_rounds_ticket_price_check"),
        sa.CheckConstraint("status IN ('open', 'closed', 'cleared')", name="lottery_rounds_status_check"),
    )
    op.add_column("lottery_entries", sa.Column("round_id", sa.Integer(), nullable=True))
    op.alter_column("lottery_entries", "ticket_price", new_column_name="legacy_ticket_price")

    # Carry the outstanding draw forward with its original per-player prices.
    op.execute("""
        WITH legacy_round AS (
            INSERT INTO lottery_rounds (cutoff, ticket_price, status)
            SELECT date_trunc('day', CURRENT_TIMESTAMP AT TIME ZONE 'UTC') AT TIME ZONE 'UTC',
                   COALESCE(MIN(legacy_ticket_price) FILTER (WHERE legacy_ticket_price > 0), 10),
                   'closed'
            FROM lottery_entries
            HAVING COUNT(*) > 0
            RETURNING id
        )
        UPDATE lottery_entries SET round_id = legacy_round.id FROM legacy_round
    """)

    op.alter_column("lottery_entries", "round_id", nullable=False)
    op.drop_constraint("lottery_entries_pkey", "lottery_entries", type_="primary")
    op.create_primary_key("lottery_entries_pkey", "lottery_entries", ["round_id", "user_id"])
    op.create_foreign_key(
        "lottery_entries_round_id_fkey",
        "lottery_entries",
        "lottery_rounds",
        ["round_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.execute("LOCK TABLE lottery_rounds, lottery_entries IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF (SELECT COUNT(DISTINCT round_id) FROM lottery_entries) > 1 THEN
                RAISE EXCEPTION 'Downgrade requires tickets in at most one lottery round';
            END IF;
        END;
        $$
    """)
    op.execute("""
        UPDATE lottery_entries AS entry
        SET legacy_ticket_price = lottery_rounds.ticket_price
        FROM lottery_rounds
        WHERE entry.round_id = lottery_rounds.id AND entry.legacy_ticket_price IS NULL
    """)
    op.drop_constraint("lottery_entries_round_id_fkey", "lottery_entries", type_="foreignkey")
    op.drop_constraint("lottery_entries_pkey", "lottery_entries", type_="primary")
    op.create_primary_key("lottery_entries_pkey", "lottery_entries", ["user_id"])
    op.drop_column("lottery_entries", "round_id")
    op.alter_column("lottery_entries", "legacy_ticket_price", new_column_name="ticket_price")
    op.drop_table("lottery_rounds")
