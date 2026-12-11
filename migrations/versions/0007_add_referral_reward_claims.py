"""Track automatic referral payouts and Discord delivery, including existing qualifiers."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "referral_reward_claims",
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("milestone", sa.SmallInteger(), nullable=False),
        sa.Column("claimed_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "milestone"),
    )
    op.add_column("invites", sa.Column("payout_processed_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.create_index(
        "ix_invites_pending_referral", "invites", ["inviter_id"],
        postgresql_where=sa.text("rewarded IS TRUE AND payout_processed_at IS NULL"),
    )
    op.create_table(
        "referral_deliveries",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("successful_invites", sa.Integer(), nullable=False),
        sa.Column("invited_names", JSONB(), nullable=False),
        sa.Column("milestones", JSONB(), nullable=False),
        sa.Column("role_milestone", sa.SmallInteger(), nullable=True),
        sa.Column("available_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "role_milestone", name="uq_referral_delivery_role"),
    )
    op.create_index(
        "ix_referral_deliveries_pending", "referral_deliveries", ["available_at"],
        postgresql_where=sa.text("completed_at IS NULL"),
    )
    # Existing successful invites start pending. Recover provable skipped-level credits too.
    op.execute("""
        UPDATE invites
        SET rewarded = TRUE
        FROM users
        WHERE invites.invited_id = users.user_id
          AND invites.inviter_id <> invites.invited_id
          AND invites.rewarded IS NOT TRUE
          AND invites.created_at <= users.joined
          AND users.level >= 5
    """)


def downgrade() -> None:
    op.drop_table("referral_deliveries")
    op.drop_index("ix_invites_pending_referral", table_name="invites")
    op.drop_column("invites", "payout_processed_at")
    op.drop_table("referral_reward_claims")
