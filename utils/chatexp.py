import logging
from datetime import datetime, timezone
import random

from services.exp_services import add_exp
from services.response_services import create_response

logger = logging.getLogger(__name__)
on_cooldown = {}  # A dictionary to store users on cooldown

async def chatexp(ctx):
    """
    Grants exp for chatting in servers
    """
    user_id = ctx.author.id
    now = datetime.now(timezone.utc)
    if user_id in on_cooldown:
        last_time = on_cooldown[user_id]
        if (now - last_time).total_seconds() < 30:  # Checks if user is still in cooldown
            return

    await add_exp_with_announcement(ctx, user_id, random.randint(1,2))

    on_cooldown[user_id] = now  # Starts the cooldown till next exp gainp

async def add_exp_with_announcement(ctx, user_id, amount):
    new_level = await add_exp(user_id, amount)
    await announce_level_up(ctx.send, ctx.author, new_level)
    return new_level


async def announce_level_up(send, user, new_level: int | None) -> None:
    """Send feedback for a level already committed by the caller."""
    if new_level is None:
        return

    try:
        await send(create_response("level_up", 1, user=user.mention, level=new_level))
    except Exception:
        logger.exception("Failed to send level-up notification for user %s at level %s", user.id, new_level)
