"""Track which UTC day the current friendship EXP counter belongs to."""

from alembic import op
import sqlalchemy as sa


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The old rows have no dates. Carry the current counters into the migration day.
    op.add_column("friendship", sa.Column(
        "daily_exp_date", sa.Date(), nullable=False,
        server_default=sa.text("(now() AT TIME ZONE 'UTC')::date"),
    ))


def downgrade() -> None:
    op.drop_column("friendship", "daily_exp_date")
