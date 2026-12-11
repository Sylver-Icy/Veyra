import asyncio
import logging
from hashlib import blake2b

from services.lottery_services import (
    claim_lottery_announcement,
    close_due_lottery_round,
    get_or_open_lottery_round,
    list_pending_lottery_announcements,
    mark_lottery_announcement_delivered,
    read_settled_lottery_result,
    release_lottery_announcement,
    settle_lottery_round,
)
from utils.embeds.lottery.lotteryembed import (
    LOTTERY_ROUND_MARKER,
    create_lottery_embed,
    create_result_embed,
)


logger = logging.getLogger(__name__)
RESULT_MESSAGE_PREFIX = "Results are out!!!!"
RESULT_HISTORY_LIMIT = 50
RESULT_DELIVERY_TIMEOUT = 30

# Temporary duct-tape multi-guild lottery targets
LOTTERY_TARGETS = [
    {
        "guild_id": 1419040189782818950,   # Veyra main
        "channel_id": 1436044897340887191
    },
    {
        "guild_id": 1334824535391997985,   # Lilith
        "channel_id": 1465704663281045750
    }
]

# Cache the latest ticket sales post for each guild.
last_lottery_messages = {}


async def _delete_previous_posts(channel, bot_user_id: int, content_prefix: str, cached_message=None):
    if cached_message:
        try:
            await cached_message.delete()
        except Exception as e:
            print(f"⚠️ Failed to delete cached lottery message in {channel.guild.id}: {e}")

    async for msg in channel.history(limit=15):
        if msg.author.id != bot_user_id:
            continue
        if not (msg.content or "").startswith(content_prefix):
            continue
        try:
            await msg.delete()
        except Exception as e:
            print(f"⚠️ Failed to delete prior lottery message in {channel.guild.id}: {e}")

async def send_lottery(bot):
    round_id, ticket_price = get_or_open_lottery_round()
    for target in LOTTERY_TARGETS:
        guild_id = target["guild_id"]
        channel_id = target["channel_id"]

        guild = bot.get_guild(guild_id)
        if not guild:
            print(f"Guild {guild_id} not found.")
            continue

        channel = guild.get_channel(channel_id)
        if not channel:
            print(f"Channel {channel_id} not found.")
            continue

        # delete old message if it exists
        old_msg = last_lottery_messages.get(guild_id)
        await _delete_previous_posts(
            channel,
            bot.user.id,
            "TIME TO TRY YOUR LUCK!!!!",
            cached_message=old_msg,
        )

        embed, view = create_lottery_embed(round_id, ticket_price)
        msg = await channel.send(
            content="TIME TO TRY YOUR LUCK!!!!",
            embed=embed,
            view=view
        )

        last_lottery_messages[guild_id] = msg


def _posted_round_id(message):
    for embed in message.embeds:
        footer = embed.footer.text or ""
        if footer.startswith(LOTTERY_ROUND_MARKER):
            round_id = footer.removeprefix(LOTTERY_ROUND_MARKER)
            if round_id.isdecimal():
                return int(round_id)
    return None


async def _find_or_post_result(channel, bot_user_id, round_id, guild_id, result):
    existing = None
    old_posts = []
    async for message in channel.history(limit=RESULT_HISTORY_LIMIT):
        if message.author.id != bot_user_id or not (message.content or "").startswith(RESULT_MESSAGE_PREFIX):
            continue

        posted_round_id = _posted_round_id(message)
        if posted_round_id == round_id:
            if existing is None:
                existing = message
        elif posted_round_id is None or posted_round_id < round_id:
            old_posts.append(message)

    # A prior worker may have posted the result just before it lost its database connection.
    if existing is not None:
        return existing, old_posts

    winner_id, ticket_id, prize = result
    content = RESULT_MESSAGE_PREFIX
    if winner_id is None:
        content += "\nNo one bought tickets today."
    else:
        content += f"\n <@{winner_id}> won today!"

    nonce = blake2b(f"lottery:{round_id}:{guild_id}".encode(), digest_size=12).hexdigest()
    message = await channel.send(
        content=content,
        embed=create_result_embed(round_id, winner_id, ticket_id, prize),
        nonce=nonce,
        enforce_nonce=True,
    )
    return message, old_posts


async def _delete_superseded_results(posts, guild_id):
    for message in posts:
        try:
            await message.delete()
        except Exception:
            logger.warning("Failed to delete old lottery result in guild %s", guild_id, exc_info=True)


async def _publish_lottery_result(bot, round_id, guild_id, channel_id):
    guild = bot.get_guild(guild_id)
    channel = guild.get_channel(channel_id) if guild else None
    if channel is None:
        logger.warning("Lottery result channel %s is unavailable in guild %s", channel_id, guild_id)
        return False

    lease_until = claim_lottery_announcement(round_id, guild_id)
    if lease_until is None:
        return False

    delivered = False
    try:
        result = read_settled_lottery_result(round_id)
        if result is None:
            raise RuntimeError(f"Lottery round {round_id} has no settled result")
        message, old_posts = await asyncio.wait_for(
            _find_or_post_result(channel, bot.user.id, round_id, guild_id, result),
            timeout=RESULT_DELIVERY_TIMEOUT,
        )
        delivered = mark_lottery_announcement_delivered(round_id, guild_id, lease_until, message.id)
    finally:
        if not delivered:
            release_lottery_announcement(round_id, guild_id, lease_until)

    if delivered and old_posts:
        try:
            await asyncio.wait_for(
                _delete_superseded_results(old_posts, guild_id),
                timeout=RESULT_DELIVERY_TIMEOUT,
            )
        except TimeoutError:
            logger.warning("Timed out deleting old lottery results in guild %s", guild_id)

    return delivered


async def publish_pending_lottery_results(bot):
    """Retry pending announcements in round order for each guild."""
    blocked_guilds = set()
    for round_id, guild_id, channel_id in list_pending_lottery_announcements():
        if guild_id in blocked_guilds:
            continue
        try:
            if await _publish_lottery_result(bot, round_id, guild_id, channel_id):
                continue
        except Exception:
            logger.exception("Failed to publish lottery round %s in guild %s", round_id, guild_id)
        blocked_guilds.add(guild_id)


async def send_result(bot):
    try:
        round_id = close_due_lottery_round()
        if round_id is not None:
            settle_lottery_round(round_id, LOTTERY_TARGETS)
    except Exception:
        logger.exception("Failed to settle due lottery round")

    await publish_pending_lottery_results(bot)
