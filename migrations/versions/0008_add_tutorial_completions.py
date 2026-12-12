"""Track tutorial completion by player and tutorial type."""

from alembic import op
import sqlalchemy as sa


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tutorial_completions",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("tutorial_type", sa.String(length=32), nullable=False),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "tutorial_type"),
    )
    # Take the drop-column lock before copying so a legacy completion cannot slip past the backfill.
    op.execute("LOCK TABLE users IN ACCESS EXCLUSIVE MODE")
    # The previous gate treated -1 as completed and did not record the completion time.
    op.execute("""
        INSERT INTO tutorial_completions (user_id, tutorial_type, completed_at)
        SELECT user_id, 'battle', NULL
        FROM users
        WHERE tutorial_state = -1
    """)
    op.drop_column("users", "tutorial_state")


def downgrade() -> None:
    op.add_column("users", sa.Column("tutorial_state", sa.Integer(), nullable=True))
    op.execute("""
        UPDATE users
        SET tutorial_state = CASE WHEN EXISTS (
            SELECT 1
            FROM tutorial_completions
            WHERE tutorial_completions.user_id = users.user_id
              AND tutorial_completions.tutorial_type = 'battle'
        ) THEN -1 ELSE 0 END
    """)
    op.drop_table("tutorial_completions")
