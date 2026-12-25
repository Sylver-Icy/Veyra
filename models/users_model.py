from sqlalchemy import Column, ForeignKey, BigInteger, String, Integer, SmallInteger, Date, TIMESTAMP, Boolean, PrimaryKeyConstraint, Text, func, CheckConstraint, Index, ForeignKeyConstraint, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import declarative_base, relationship


Base = declarative_base()

class User(Base):
    __tablename__ = 'users'

    user_id = Column(BigInteger, primary_key=True)
    user_name = Column(String(40), nullable=False)
    exp = Column(Integer, default=0)
    level = Column(SmallInteger, default=1)
    joined = Column(TIMESTAMP, nullable=False)
    starter_given = Column(Boolean, nullable=False, default=False)
    energy = Column(Integer, default=0)
    campaign_stage = Column(Integer, default=1)
    starter_loan_given = Column(Boolean, nullable=False, default=False)
    notif = Column(Boolean, nullable=False, default=True)

    wallet = relationship('Wallet', back_populates='user', uselist=False, cascade='all, delete')
    inventory = relationship('Inventory', back_populates='user', cascade='all, delete')
    marketplace = relationship('Marketplace', back_populates = 'user')
    upgrades = relationship("Upgrades", back_populates="user")
    quests = relationship("UserQuest", back_populates="user", cascade="all, delete")
    game_events = relationship("GameEvent", back_populates="user", cascade="all, delete")
    user_stats = relationship("UserStats", back_populates="user", uselist=False, cascade="all, delete")

    effects = relationship(
        "UserEffects",
        back_populates="user",
        cascade="all, delete"
    )

    friendship = relationship(
        "Friendship",
        back_populates="user",
        uselist=False,
        cascade="all, delete"
    )

    battle_loadout = relationship(
        "BattleLoadout",
        back_populates="user",
        uselist=False,
        cascade="all, delete"
    )

    loans = relationship(
        'Loan',
        back_populates='user',
        cascade='all, delete'
    )

    battle_queue = relationship(
        "BattleQueue",
        back_populates="user",
        uselist=False,
        cascade="all, delete"
    )

class TutorialCompletion(Base):
    __tablename__ = 'tutorial_completions'

    user_id = Column(BigInteger, ForeignKey('users.user_id', ondelete='CASCADE'), primary_key=True)
    tutorial_type = Column(String(32), primary_key=True)
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True, server_default=func.now())


class UserStats(Base):
    __tablename__ = 'user_stats'

    user_id = Column(BigInteger, ForeignKey('users.user_id', ondelete='CASCADE'), primary_key=True)
    battles_won = Column(Integer, default=0)
    races_won = Column(Integer, default=0)
    longest_quest_streak = Column(Integer, default=0)
    weekly_rank1_count = Column(Integer, default=0)
    biggest_lottery_win = Column(Integer, default=0)
    updated_at = Column(TIMESTAMP, default=func.now())

    user = relationship("User", back_populates="user_stats")


class WeeklyLeaderboardResult(Base):
    __tablename__ = 'weekly_leaderboard_results'
    __table_args__ = (
        CheckConstraint('EXTRACT(DOW FROM week_start) = 0', name='weekly_leaderboard_sunday_check'),
    )

    week_start = Column(Date, primary_key=True)
    standings = Column(JSONB(none_as_null=True), nullable=True)  # NULL marks the migration week.
    message_id = Column(BigInteger, nullable=True)
    lease_until = Column(TIMESTAMP(timezone=True), nullable=True)


class GameEvent(Base):
    __tablename__ = 'game_events'
    __table_args__ = (
        Index('idx_game_events_user_created_at', 'user_id', 'created_at'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        nullable=False,
        index=True
    )
    event_type = Column(String(100), nullable=False)
    summary = Column(Text, nullable=False)
    event_data = Column(JSONB, nullable=False, default=dict)
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())

    user = relationship("User", back_populates="game_events")


class Wallet(Base):
    __tablename__ = 'wallet'

    user_id = Column(BigInteger, ForeignKey('users.user_id', ondelete='CASCADE'), primary_key=True)
    gold = Column(Integer, default=0)
    chip = Column(Integer,default=0)
    robbery_shield_until = Column(TIMESTAMP(timezone=True), nullable=True)

    user = relationship("User", back_populates="wallet")


# New UserQuest model replacing Quests
class UserQuest(Base):
    __tablename__ = 'quests'

    id = Column(Integer, primary_key=True, autoincrement=True)

    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        nullable=False,
        index=True
    )

    quest_id = Column(String(100), nullable=False)

    progress = Column(Integer, nullable=False, default=0)
    target = Column(Integer, nullable=False)

    started_at = Column(TIMESTAMP, nullable=False, server_default=func.now())
    expires_at = Column(TIMESTAMP, nullable=False)

    completed = Column(Boolean, nullable=False, default=False)
    completed_at = Column(TIMESTAMP, nullable=True)
    rewards_claimed = Column(Boolean, nullable=False, default=False)

    __table_args__ = (
        Index('idx_user_quest_active', 'user_id', 'completed'),
    )

    user = relationship("User", back_populates="quests")




class Daily(Base):
    __tablename__ = 'daily'

    user_id = Column(BigInteger, primary_key=True)
    last_number_game = Column(TIMESTAMP, nullable=True)

class LotteryRound(Base):
    __tablename__ = 'lottery_rounds'
    __table_args__ = (
        CheckConstraint('ticket_price > 0', name='lottery_rounds_ticket_price_check'),
        CheckConstraint("status IN ('open', 'closed', 'cleared', 'settled', 'needs_review')", name='lottery_rounds_status_check'),
        CheckConstraint("""
            (status = 'settled' AND settled_at IS NOT NULL AND prize_pool IS NOT NULL AND (
                    (winner_id IS NULL AND winning_ticket IS NULL AND prize_pool = 0)
                    OR (winner_id IS NOT NULL AND winning_ticket IS NOT NULL AND prize_pool > 0)
                )) OR (
                    status <> 'settled' AND settled_at IS NULL AND prize_pool IS NULL
                    AND winner_id IS NULL AND winning_ticket IS NULL
                )
        """, name='lottery_rounds_outcome_check'),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    cutoff = Column(TIMESTAMP(timezone=True), nullable=False, unique=True)
    ticket_price = Column(Integer, nullable=False)
    status = Column(String(16), nullable=False, server_default='open')
    winner_id = Column(BigInteger, nullable=True)
    winning_ticket = Column(Integer, nullable=True)
    prize_pool = Column(BigInteger, nullable=True)
    settled_at = Column(TIMESTAMP(timezone=True), nullable=True)


class LotteryEntries(Base):
    __tablename__ = 'lottery_entries'

    round_id = Column(
        Integer,
        ForeignKey('lottery_rounds.id', name='lottery_entries_round_id_fkey', ondelete='CASCADE'),
        primary_key=True,
    )
    user_id = Column(BigInteger, primary_key=True)
    tickets = Column(JSONB, default=list)
    legacy_ticket_price = Column(Integer, nullable=True)


class LotteryAnnouncement(Base):
    __tablename__ = 'lottery_announcements'

    round_id = Column(
        Integer,
        ForeignKey('lottery_rounds.id', name='lottery_announcements_round_id_fkey', ondelete='CASCADE'),
        primary_key=True,
    )
    guild_id = Column(BigInteger, primary_key=True)
    channel_id = Column(BigInteger, nullable=False)
    message_id = Column(BigInteger, nullable=True)
    lease_until = Column(TIMESTAMP(timezone=True), nullable=True)


class Friendship(Base):
    __tablename__ = 'friendship'

    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        primary_key=True
    )
    friendship_exp = Column(Integer, default=0)
    daily_exp = Column(Integer, default=0)
    daily_exp_date = Column(Date, nullable=False, server_default=text("(now() AT TIME ZONE 'UTC')::date"))

    user = relationship("User", back_populates="friendship")

class Upgrades(Base):
    __tablename__ = 'user_upgrades'
    __table_args__ = (
        PrimaryKeyConstraint('user_id', 'upgrade_name'),
        ForeignKeyConstraint(
            ['upgrade_name', 'level'],
            ['upgrade_definitions.upgrade_name', 'upgrade_definitions.level'],
        ),
    )

    user_id = Column(BigInteger, ForeignKey('users.user_id', ondelete='CASCADE'))
    upgrade_name = Column(String(50), nullable=False)
    level = Column(Integer, default=0)

    user = relationship("User", back_populates="upgrades")
    definition = relationship("UpgradeDefinitions", back_populates="upgrades")

class UpgradeDefinitions(Base):
    __tablename__ = 'upgrade_definitions'
    __table_args__ = (
        PrimaryKeyConstraint('upgrade_name', 'level'),
    )

    upgrade_name = Column(String(50), primary_key=True)
    level = Column(Integer, primary_key=True)
    cost = Column(Integer, nullable=False)
    effect_description = Column(Text)
    upgrades = relationship("Upgrades", back_populates="definition")

class BattleLoadout(Base):
    __tablename__ = 'battle_loadout'

    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        primary_key=True
    )

    weapon = Column(String(50))
    spell = Column(String(50))
    win_streak = Column(Integer, default=0)

    user = relationship("User", back_populates="battle_loadout")


# Loans model
class Loan(Base):
    __tablename__ = 'loans'

    id = Column(Integer, primary_key=True, autoincrement=True)

    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        nullable=False,
        index=True
    )

    loan_pack_id = Column(Integer, nullable=False)

    status = Column(String, nullable=False, default='active')

    issued_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())
    due_date = Column(TIMESTAMP(timezone=True), nullable=False, index=True)

    paid_at = Column(TIMESTAMP(timezone=True), nullable=True)
    defaulted_at = Column(TIMESTAMP(timezone=True), nullable=True)

    due_reminder_sent = Column(Boolean, nullable=False, default=False)

    __table_args__ = (
        CheckConstraint(
            'NOT (paid_at IS NOT NULL AND defaulted_at IS NOT NULL)',
            name='loans_paid_or_defaulted_check'
        ),
    )

    user = relationship('User', back_populates='loans')


# Invites model
class Invites(Base):
    __tablename__ = 'invites'
    __table_args__ = (
        PrimaryKeyConstraint('inviter_id', 'invited_id'),
        Index(
            'ix_invites_pending_referral',
            'inviter_id',
            postgresql_where=text('rewarded IS TRUE AND payout_processed_at IS NULL'),
        ),
    )

    inviter_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        nullable=False
    )

    invited_id = Column(
        BigInteger,
        nullable=False,
        unique=True
    )

    rewarded = Column(Boolean, default=False)
    created_at = Column(TIMESTAMP, server_default=func.now())
    payout_processed_at = Column(TIMESTAMP(timezone=True), nullable=True)

    inviter = relationship(
        "User",
        foreign_keys=[inviter_id]
    )


class ReferralRewardClaim(Base):
    __tablename__ = 'referral_reward_claims'

    user_id = Column(BigInteger, ForeignKey('users.user_id', ondelete='CASCADE'), primary_key=True)
    milestone = Column(SmallInteger, primary_key=True)
    claimed_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())


class ReferralDelivery(Base):
    __tablename__ = 'referral_deliveries'
    __table_args__ = (
        UniqueConstraint('user_id', 'role_milestone', name='uq_referral_delivery_role'),
        Index(
            'ix_referral_deliveries_pending',
            'available_at',
            postgresql_where=text('completed_at IS NULL'),
        ),
    )

    id = Column(BigInteger, primary_key=True)
    user_id = Column(BigInteger, ForeignKey('users.user_id', ondelete='CASCADE'), nullable=False)
    successful_invites = Column(Integer, nullable=False)
    invited_names = Column(JSONB, nullable=False)
    milestones = Column(JSONB, nullable=False)
    role_milestone = Column(SmallInteger, nullable=True)
    available_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())
    completed_at = Column(TIMESTAMP(timezone=True), nullable=True)


class EnergyRecoveryState(Base):
    __tablename__ = 'energy_recovery_state'
    __table_args__ = (
        CheckConstraint('id = 1', name='energy_recovery_state_single_row_check'),
    )

    id = Column(SmallInteger, primary_key=True, autoincrement=False)
    last_tick = Column(TIMESTAMP(timezone=True), nullable=False)


class UserEffects(Base):
    __tablename__ = 'user_effects'
    __table_args__ = (
        PrimaryKeyConstraint('user_id', 'effect_name'),
    )

    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        nullable=False,
        index=True
    )

    effect_name = Column(Text, nullable=False)
    strain = Column(Integer, nullable=False)
    expire_at = Column(TIMESTAMP, nullable=True)

    user = relationship(
        "User",
        back_populates="effects"
    )

class PvpWager(Base):
    __tablename__ = 'pvp_wagers'
    __table_args__ = (
        CheckConstraint('challenger_id <> target_id', name='pvp_wagers_different_players_check'),
        CheckConstraint('bet > 0', name='pvp_wagers_positive_bet_check'),
        CheckConstraint("status IN ('active', 'settled', 'refunded')", name='pvp_wagers_status_check'),
        CheckConstraint('winner_id IN (challenger_id, target_id)', name='pvp_wagers_winner_check'),
        Index('ix_pvp_wagers_active_expiry', 'expires_at', postgresql_where=text("status = 'active'")),
    )

    # The Discord interaction ID is stable if the same challenge is processed twice.
    id = Column(BigInteger, primary_key=True, autoincrement=False)
    challenger_id = Column(BigInteger, ForeignKey('wallet.user_id'), nullable=False)
    target_id = Column(BigInteger, ForeignKey('wallet.user_id'), nullable=False)
    bet = Column(Integer, nullable=False)
    status = Column(String(8), nullable=False)
    expires_at = Column(TIMESTAMP(timezone=True), nullable=False)
    winner_id = Column(BigInteger, nullable=True)


class BattleQueue(Base):
    __tablename__ = 'battle_queue'

    user_id = Column(
        BigInteger,
        ForeignKey('users.user_id', ondelete='CASCADE'),
        primary_key=True
    )

    min_bet = Column(Integer, nullable=False)
    max_bet = Column(Integer, nullable=False)
    score = Column(Integer, default=0)
    created_at = Column(TIMESTAMP, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            'min_bet > 0 OR (min_bet = 0 AND max_bet = 0)',
            name='battle_queue_min_bet_check',
        ),
        CheckConstraint('max_bet >= min_bet', name='battle_queue_max_bet_check'),
        Index('idx_battle_queue_bet_range', 'min_bet', 'max_bet'),
    )

    user = relationship("User", back_populates="battle_queue")
