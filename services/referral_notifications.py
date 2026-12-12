import asyncio
import logging
from datetime import timedelta

import discord
from discord.ext import pages
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from domain.refferals.rules import INVITE_REWARDS
from models.users_model import ReferralDelivery, ReferralRewardClaim
from services.notif_services import notif_enabled
from services.refferal_services import REFERRAL_GUILD_ID, award_referral_rewards, list_pending_referral_inviters
from utils.embeds.notif.referralembed import build_referral_dm_pages


logger = logging.getLogger(__name__)
DELIVERY_TIMEOUT = 30
DELIVERY_LEASE = timedelta(minutes=2)
RETRY_DELAY = timedelta(minutes=5)


def _list_due_deliveries() -> list[int]:
    with Session() as session:
        return session.scalars(
            select(ReferralDelivery.id)
            .where(ReferralDelivery.completed_at.is_(None), ReferralDelivery.available_at <= func.now())
            .order_by(ReferralDelivery.available_at, ReferralDelivery.id)
        ).all()


def _lease_delivery(delivery_id: int):
    with Session.begin() as session:
        return session.execute(
            update(ReferralDelivery)
            .where(
                ReferralDelivery.id == delivery_id,
                ReferralDelivery.completed_at.is_(None),
                ReferralDelivery.available_at <= func.now(),
            )
            .values(available_at=func.now() + DELIVERY_LEASE)
            .returning(
                ReferralDelivery.id,
                ReferralDelivery.user_id,
                ReferralDelivery.successful_invites,
                ReferralDelivery.invited_names,
                ReferralDelivery.milestones,
                ReferralDelivery.role_milestone,
                ReferralDelivery.available_at,
            )
        ).one_or_none()


def _finish_delivery(delivery, complete: bool) -> None:
    with Session.begin() as session:
        stmt = update(ReferralDelivery).where(
            ReferralDelivery.id == delivery.id,
            ReferralDelivery.completed_at.is_(None),
            ReferralDelivery.available_at == delivery.available_at,
        )
        if not complete:
            session.execute(stmt.values(available_at=func.now() + RETRY_DELAY))
            return

        finished = session.scalar(stmt.values(completed_at=func.now()).returning(ReferralDelivery.id))
        if finished is None or delivery.role_milestone is None:
            return

        newly_paid = session.scalar(
            insert(ReferralRewardClaim)
            .values(user_id=delivery.user_id, milestone=delivery.role_milestone)
            .on_conflict_do_nothing()
            .returning(ReferralRewardClaim.milestone)
        )
        if newly_paid is not None:
            session.add(ReferralDelivery(
                user_id=delivery.user_id,
                successful_invites=delivery.successful_invites,
                invited_names=delivery.invited_names,
                milestones=[newly_paid],
            ))


async def _get_or_create_referral_role(guild, role_name: str):
    # Discord allows duplicate role names. Serialize lookup and creation across workers.
    with Session.begin() as session:
        if not session.scalar(select(func.pg_try_advisory_xact_lock(guild.id))):
            raise RuntimeError("Another worker is checking the referral role. Will retry.")

        roles = [role for role in await guild.fetch_roles() if role.name == role_name]
        if len(roles) > 1:
            raise LookupError(f"Referral role {role_name!r} is ambiguous.")
        if roles:
            return roles[0]

        return await guild.create_role(
            name=role_name,
            permissions=discord.Permissions.none(),
            hoist=False,
            mentionable=False,
            reason="Create the automatic referral milestone reward",
        )


async def _deliver_role(bot, delivery) -> None:
    guild = bot.get_guild(REFERRAL_GUILD_ID)
    if guild is None:
        raise LookupError("The referral guild is unavailable.")
    role_name = INVITE_REWARDS[delivery.role_milestone]["name"]
    role = await _get_or_create_referral_role(guild, role_name)

    # Fetch another snapshot on retry in case Discord granted it before our commit failed.
    member = await guild.fetch_member(delivery.user_id)
    if role not in member.roles:
        await member.add_roles(
            role, reason=f"Referral reward for {delivery.role_milestone} successful invites", atomic=True,
        )


def _dm_settings(delivery) -> tuple[bool, bool]:
    with Session() as session:
        if not notif_enabled(delivery.user_id, session):
            return False, False

        last_milestone = max(INVITE_REWARDS)
        role_pending = (
            delivery.successful_invites >= last_milestone
            and session.get(ReferralRewardClaim, (delivery.user_id, last_milestone)) is None
        )
        return True, role_pending


async def _deliver_dm(bot, delivery) -> None:
    enabled, role_pending = await asyncio.to_thread(_dm_settings, delivery)
    if not enabled:
        return

    embeds = build_referral_dm_pages(
        delivery.invited_names,
        delivery.milestones,
        delivery.successful_invites,
        role_pending=role_pending,
    )
    user = await bot.fetch_user(delivery.user_id)
    send_options = {
        "embed": embeds[0],
        "allowed_mentions": discord.AllowedMentions.none(),
        "nonce": f"ref:{delivery.id}",
        "enforce_nonce": True,
    }
    if len(embeds) == 1:
        await user.send(**send_options)
        return

    # Attach Pycord's paginator directly because this DM has no command context.
    paginator = pages.Paginator(pages=embeds, timeout=24 * 60 * 60)
    paginator.user = user
    paginator.update_buttons()
    paginator.message = await user.send(**send_options, view=paginator)


async def _process_delivery(bot, delivery) -> None:
    try:
        async with asyncio.timeout(DELIVERY_TIMEOUT):
            if delivery.role_milestone is None:
                await _deliver_dm(bot, delivery)
            else:
                await _deliver_role(bot, delivery)
    except (discord.Forbidden, discord.NotFound):
        # Closed DMs are terminal. Role permissions or guild membership can recover.
        complete = delivery.role_milestone is None
        if not complete:
            logger.warning("Cannot assign the referral role to user %s. Will retry.", delivery.user_id)
    except Exception:
        complete = False
        logger.exception("Failed to send referral delivery %s. Will retry.", delivery.id)
    else:
        complete = True

    await asyncio.to_thread(_finish_delivery, delivery, complete)


async def process_referrals(bot) -> None:
    """Process committed qualifications, then deliver Discord work independently."""
    for user_id in await asyncio.to_thread(list_pending_referral_inviters):
        try:
            await asyncio.to_thread(award_referral_rewards, user_id)
        except Exception:
            logger.exception("Failed to award referral rewards for user %s. Will retry.", user_id)

    for delivery_id in await asyncio.to_thread(_list_due_deliveries):
        try:
            delivery = await asyncio.to_thread(_lease_delivery, delivery_id)
            if delivery is not None:
                await _process_delivery(bot, delivery)
        except Exception:
            logger.exception("Failed to process referral delivery %s. Will retry.", delivery_id)
