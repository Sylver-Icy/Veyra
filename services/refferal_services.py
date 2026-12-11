"""
Referral / Invite Tracking Service

Responsible for:
- Storing inviter -> invited relationships
- Tracking successful invites (level 5 reached)
- Providing invite statistics
- Detecting which Discord invite was used on join

Design Goals:
- No reward is granted on join
- Rewards are granted only when invited user reaches level 5
- Only Veyra's main server is tracked
"""

import asyncio
from contextlib import nullcontext

from sqlalchemy import select, func, update
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from domain.refferals.rules import INVITE_REWARDS, get_reward_info_for_invites
from models.inventory_model import Inventory
from models.users_model import Invites, ReferralDelivery, ReferralRewardClaim, User, Wallet
from services.economy_services import add_chip
from services.inventory_services import give_item
from services.users_services import is_user
from utils.custom_errors import UserNotFoundError


REFERRAL_GUILD_ID = 1419040189782818950

# ============================================================
# DATABASE OPERATIONS
# ============================================================

def add_new_invite(inviter_id: int, invited_id: int):
    """
    Stores a new inviter -> invited relationship.

    Called when a member joins and we successfully detect
    which invite link was used.

    This does NOT grant rewards.
    """

    if inviter_id == invited_id:
        return

    with Session.begin() as session:
        if not is_user(inviter_id, session):
            return

        session.execute(
            insert(Invites)
            .values(inviter_id=inviter_id, invited_id=invited_id)
            .on_conflict_do_nothing(index_elements=[Invites.invited_id])
        )


def mark_inv_successful(inviter_id: int, invited_id: int, session=None):
    """
    Mark an invitation as qualified for automatic processing.

    Called in the EXP transaction when the invited user reaches or passes level 5.
    """

    with (Session() if session is None else nullcontext(session)) as db_session:
        row = db_session.get(Invites, (inviter_id, invited_id))
        if row and row.rewarded is not True:
            row.rewarded = True
            if session is None:
                db_session.commit()


def get_inviter(invited_id: int, session=None):
    """
    Returns inviter_id for a given invited user
    if they were invited and not yet rewarded.
    """

    with (Session() if session is None else nullcontext(session)) as db_session:
        stmt = select(Invites.inviter_id).where(
            Invites.invited_id == invited_id,
            Invites.inviter_id != invited_id,
            Invites.rewarded.is_not(True),
        )

        return db_session.execute(stmt).scalar_one_or_none()


def count_total_invites(user_id: int, session):
    """
    Returns total number of people user has invited.
    """

    stmt = select(func.count()).where(
        Invites.inviter_id == user_id,
        Invites.invited_id != user_id,
    )

    return session.execute(stmt).scalar_one()


def count_total_successful_invites(user_id: int, session):
    """
    Returns number of successful invites
    (invited users who reached level 5).
    """

    stmt = select(func.count()).where(
        Invites.inviter_id == user_id,
        Invites.invited_id != user_id,
        Invites.rewarded.is_(True),
    )

    return session.execute(stmt).scalar_one()


def list_pending_referral_inviters() -> list[int]:
    with Session() as session:
        return session.scalars(
            select(Invites.inviter_id)
            .where(
                Invites.rewarded.is_(True),
                Invites.payout_processed_at.is_(None),
                Invites.inviter_id != Invites.invited_id,
            )
            .distinct()
            .order_by(Invites.inviter_id)
        ).all()


def award_referral_rewards(user_id: int) -> None:
    """Pay every unlocked game tier and queue Discord delivery in the same transaction."""
    with Session.begin() as session:
        # Serialize this inviter's payouts and follow the wallet-before-inventory lock order.
        if session.get(Wallet, user_id, with_for_update=True) is None:
            raise UserNotFoundError(user_id)

        qualified = session.execute(
            select(Invites.invited_id, Invites.payout_processed_at, User.user_name)
            .outerjoin(User, User.user_id == Invites.invited_id)
            .where(
                Invites.inviter_id == user_id,
                Invites.invited_id != user_id,
                Invites.rewarded.is_(True),
            )
            .order_by(Invites.created_at, Invites.invited_id)
        ).all()
        pending = [row for row in qualified if row.payout_processed_at is None]
        if not pending:
            return

        successful_invites = len(qualified)
        already_paid = set(session.scalars(
            select(ReferralRewardClaim.milestone).where(ReferralRewardClaim.user_id == user_id)
        ))

        milestones = []
        role_milestone = None
        for milestone, reward in sorted(INVITE_REWARDS.items()):
            if milestone > successful_invites or milestone in already_paid:
                continue
            if reward["type"] == "role":
                role_milestone = milestone
                continue

            if reward["type"] == "Chips":
                add_chip(user_id, reward["amount"], session=session)
            else:
                item_id = reward["item_id"]
                session.get(Inventory, (user_id, item_id), with_for_update=True)
                give_item(user_id, item_id, reward["amount"], overflow=True, session=session)

            session.add(ReferralRewardClaim(user_id=user_id, milestone=milestone))
            milestones.append(milestone)

        notice = {
            "user_id": user_id,
            "successful_invites": successful_invites,
            "invited_names": [row.user_name or "A former player" for row in pending],
        }
        session.add(ReferralDelivery(**notice, milestones=milestones))
        if role_milestone is not None:
            session.execute(
                insert(ReferralDelivery)
                .values(**notice, milestones=[], role_milestone=role_milestone)
                .on_conflict_do_nothing(index_elements=[ReferralDelivery.user_id, ReferralDelivery.role_milestone])
            )

        # A different invite can qualify during this transaction. Leave it for the next pass.
        session.execute(
            update(Invites)
            .where(Invites.invited_id.in_([row.invited_id for row in pending]))
            .values(payout_processed_at=func.now())
        )


# ============================================================
# REFERRAL CARD DATA AGGREGATION
# ============================================================



def get_referral_card_data(user_id: int):
    """
    Aggregates all referral-related stats into a single JSON payload
    for referral card embeds.
    """

    with Session() as session:

        total_invites = count_total_invites(user_id, session)
        successful_invites = count_total_successful_invites(user_id, session)

        reward_info = get_reward_info_for_invites(successful_invites)

        current_milestone = None
        current_reward_name = None
        next_milestone = None
        next_reward_name = None

        if reward_info:
            current_milestone = reward_info.get("milestone")
            current_reward_name = reward_info.get("name") or reward_info.get("type")

        milestones = sorted(INVITE_REWARDS.keys())

        for m in milestones:
            if m > successful_invites:
                next_milestone = m
                next_reward = INVITE_REWARDS[m]
                next_reward_name = next_reward.get("name") or next_reward.get("type")
                break

        return {
            "total_invites": total_invites,
            "successful_invites": successful_invites,
            "current_milestone": current_milestone,
            "current_reward_name": current_reward_name,
            "next_milestone": next_milestone,
            "next_reward_name": next_reward_name
        }


# ============================================================
# DISCORD INVITE TRACKING
# ============================================================

# Stores invite snapshots for Veyra's main guild
INVITE_CACHE = {}
_invite_cache_lock = asyncio.Lock()


async def create_inv_cache(bot, main_guild_id: int = REFERRAL_GUILD_ID):
    """
    Creates initial snapshot of invite usage.

    Call once inside on_ready().
    """

    guild = bot.get_guild(main_guild_id)
    if not guild:
        return

    async with _invite_cache_lock:
        INVITE_CACHE[main_guild_id] = await guild.invites()


async def handle_member_join(bot, member, main_guild_id: int = REFERRAL_GUILD_ID):
    """
    Detects which invite link was used when a member joins
    and stores inviter -> invited relationship.

    Call inside on_member_join().
    """

    if member.guild.id != main_guild_id or member.bot:
        return

    guild = bot.get_guild(main_guild_id)
    if not guild:
        return

    async with _invite_cache_lock:
        before = INVITE_CACHE.get(main_guild_id, [])
        after = await guild.invites()
        INVITE_CACHE[main_guild_id] = after

    before_uses = {invite.code: invite.uses for invite in before if invite.uses is not None}
    increased = [
        invite for invite in after
        if invite.uses is not None and invite.uses > before_uses.get(invite.code, invite.uses)
    ]
    if len(increased) == 1 and increased[0].inviter is not None:
        add_new_invite(increased[0].inviter.id, member.id)
