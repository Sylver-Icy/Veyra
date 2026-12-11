"""Persist weekly leaderboard results and announcement delivery."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "weekly_leaderboard_results",
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("standings", JSONB(none_as_null=True), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("lease_until", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("week_start"),
        sa.CheckConstraint("EXTRACT(DOW FROM week_start) = 0", name="weekly_leaderboard_sunday_check"),
    )
    # The previous scheduler may already have awarded this week's win.
    op.execute("""
        INSERT INTO weekly_leaderboard_results (week_start)
        SELECT utc_day - CAST(EXTRACT(DOW FROM utc_day) AS integer)
        FROM (SELECT CAST(CURRENT_TIMESTAMP AT TIME ZONE 'UTC' AS date) AS utc_day) AS today
    """)


def downgrade() -> None:
    op.drop_table("weekly_leaderboard_results")
