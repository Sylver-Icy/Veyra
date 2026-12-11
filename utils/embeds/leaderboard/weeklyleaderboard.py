import asyncio
import logging

from services.leaderboard_services import (
    claim_weekly_leaderboard_announcement,
    finish_weekly_leaderboard_announcement,
    list_pending_leaderboard_weeks,
    record_weekly_leaderboard,
)
from utils.embeds.leaderboard.leaderboardembed import weekly_gold_leaderboard


logger = logging.getLogger(__name__)


async def send_weekly_leaderboard(bot, guild_id=1419040189782818950, channel_id=1419055380557992037):
    """Record the current week's result and deliver any pending announcements."""
    try:
        await asyncio.to_thread(record_weekly_leaderboard)
    except Exception:
        logger.exception("Failed to record the weekly leaderboard")

    pending_weeks = await asyncio.to_thread(list_pending_leaderboard_weeks)
    if not pending_weeks:
        return

    guild = bot.get_guild(guild_id)
    channel = guild.get_channel(channel_id) if guild else None
    if channel is None:
        logger.warning("Weekly leaderboard channel %s is unavailable in guild %s", channel_id, guild_id)
        return

    for week_start in pending_weeks:
        claim = await asyncio.to_thread(claim_weekly_leaderboard_announcement, week_start)
        if claim is None:
            continue
        standings, lease_until = claim

        message_id = None
        try:
            async with asyncio.timeout(30):
                embed = await weekly_gold_leaderboard(bot, standings)
                message = await channel.send(
                    content="Hi everyone 👑 Weekly Leaderboard Drop!",
                    embed=embed,
                    nonce=f"weekly-{week_start.isoformat()}",
                    enforce_nonce=True,
                )
            message_id = message.id
        except Exception:
            logger.exception("Failed to send the weekly leaderboard for %s", week_start)
        finally:
            await asyncio.to_thread(
                finish_weekly_leaderboard_announcement, week_start, lease_until, message_id,
            )
