"""Allow zero-stake entries in the PvP queue."""

from alembic import op


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("battle_queue_min_bet_check", "battle_queue", type_="check")
    op.create_check_constraint(
        "battle_queue_min_bet_check",
        "battle_queue",
        "min_bet > 0 OR (min_bet = 0 AND max_bet = 0)",
    )


def downgrade() -> None:
    op.drop_constraint("battle_queue_min_bet_check", "battle_queue", type_="check")
    op.create_check_constraint("battle_queue_min_bet_check", "battle_queue", "min_bet > 0")
