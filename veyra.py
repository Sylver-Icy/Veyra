# veyra.py
"""
Main module for the Veyra Discord bot.

This module initializes the bot, sets up global checks, event handlers,
loads cogs, and starts the bot. It also manages background jobs and
handles inline command invocation and EXP system integration.
"""

import asyncio
import random
import re

import os
import sys
import logging
from utils.logger import setup_logging
import discord
from discord.ext import commands
from discord.ext.commands import Context
from discord import ApplicationContext

from dotenv import load_dotenv
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

# Load and validate configuration before importing database-backed modules.
load_dotenv("veyra.env")
ENABLE_TALK_TO_VEYRA = os.getenv("ENABLE_TALK_TO_VEYRA", "").strip().lower() in {
    "1", "true", "yes", "on"
}
setup_logging()
logger = logging.getLogger(__name__)

TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
db_url = os.getenv("DB_URL", "")
config_errors = []

if not TOKEN:
    config_errors.append("DISCORD_TOKEN is required.")
elif not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}", TOKEN):
    config_errors.append("DISCORD_TOKEN must be a bare Discord bot token.")

if not db_url.strip():
    config_errors.append("DB_URL is required.")
else:
    try:
        database_url = make_url(db_url)
        if database_url.get_backend_name() != "postgresql" or database_url.get_dialect().is_async:
            config_errors.append("DB_URL must use a synchronous PostgreSQL driver.")
        elif database_url.port is not None and not 1 <= database_url.port <= 65535:
            config_errors.append("DB_URL must use a port between 1 and 65535.")
    except (ArgumentError, ValueError):
        config_errors.append("DB_URL must be a valid PostgreSQL URL with a recognized driver.")

if ENABLE_TALK_TO_VEYRA and not os.getenv("CONVO_MODEL_API_KEY", "").strip():
    config_errors.append("CONVO_MODEL_API_KEY is required when ENABLE_TALK_TO_VEYRA is enabled.")

if config_errors:
    for message in config_errors:
        logger.critical("Configuration error. %s", message)
    sys.exit(1)

# SQLAlchemy model registration
import models  # Ensures all models are registered

from database.migrate import MigrationError, upgrade_database
from database.sessionmaker import engine

try:
    upgrade_database(engine)
except MigrationError as error:
    logger.critical("Startup stopped. %s", error)
    sys.exit(1)

from database.seed import seed_core_data

# Some services cache item definitions when they are imported.
seed_core_data(engine)

# Services
from services.users_services import is_user
if ENABLE_TALK_TO_VEYRA:
    from services.talk_to_veyra.chat_services import (
        ConversationServiceError,
        brain,
        fetch_channel_msgs,
        handle_user_message,
    )
    from services.talk_to_veyra.user_builder import build_chat_user
from services.onboadingservices import greet
from services.response_services import create_response
from services.tutorial_services import tutorial_guard
from services.refferal_services import create_inv_cache, handle_member_join

from utils.chatexp import chatexp
from utils.embeds.lottery.sendlottery import send_lottery
from utils.jobs import prepare_daily_shops, schedule_jobs, scheduler
from utils.fuzzy import get_closest_command
from utils.custom_errors import WrongChannelError, ServerRestrictedError, DMsDisabledError


from domain.guild.guild_config import get_config, is_channel_allowed, ChannelPolicy

# from nsfw_classifier.nsfw_classifier import classify  # Optional feature

# Bot setup
intents = discord.Intents.default()
intents.members = True
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, case_insensitive=True, help_command=None)



INLINE_COMMANDS = frozenset({"flipcoin"})
INLINE_COMMAND_PATTERN = re.compile(r"(?<![\w!])!([\w-]+)")


# ─── GLOBAL CHECKS ────────────────────────────────────────────────

@bot.check
async def block_dms(ctx):
    # disallow using bot in DMs during alpha
    if ctx.guild is None:
        raise DMsDisabledError()
    return True

@bot.check
async def is_registered(ctx):
    """
    Global check to ensure a user is registered before using most commands.
    Allows basic commands like helloVeyra/help unconditionally.
    """
    if ctx.command.name in ["helloVeyra", "help"]:
        return True

    if not is_user(ctx.author.id):
        await ctx.send("You are not frnds with Veyra! Use `!helloVeyra` to get started.")
        return False

    return True

@bot.check
async def channel_policy_guard(ctx):
    # no command = ignore
    if ctx.command is None or ctx.guild is None:
        return True

    cfg = get_config(ctx.guild.id)

    # get policy label from command callback function
    callback = getattr(ctx.command, "callback", None) or ctx.command
    policy_label = getattr(callback, "__channel_policy__", "spam")

    #convert to ChannelPolicy
    policy = ChannelPolicy.ANY if policy_label == "non_spam" else ChannelPolicy.SPAM_ONLY

    #validate channel
    if is_channel_allowed(cfg, ctx.channel.id, policy):
        return True

    #raise pretty error
    allowed_ids = cfg.allowed_spam_channel_ids if policy == ChannelPolicy.SPAM_ONLY else (cfg.allowed_non_spam_channel_ids or set()) | (cfg.allowed_spam_channel_ids or set())
    if allowed_ids:
        chans = " ".join(f"<#{cid}>" for cid in allowed_ids)
        raise WrongChannelError(f"❌ Use this command in: {chans}")

    raise WrongChannelError("❌ This command isn’t allowed in this channel.")


def _extract_slash_command_path_and_args(ctx: ApplicationContext):
    """Extract the full slash command path and concrete option values.

    Discord nested slash commands (for example `/check wallet`) store the
    subcommand name inside `interaction.data.options`, not in `ctx.options`.
    """
    interaction = getattr(ctx, "interaction", None)
    data = getattr(interaction, "data", None) or {}

    if not isinstance(data, dict):
        fallback_name = getattr(ctx.command, "qualified_name", ctx.command.name)
        fallback_args = list(ctx.options.values()) if ctx.options else []
        return fallback_name, fallback_args

    path_parts = []
    arg_values = []

    root_name = data.get("name")
    if root_name:
        path_parts.append(str(root_name))

    current_options = data.get("options") or []

    while current_options:
        first = current_options[0]
        if not isinstance(first, dict) or first.get("type") not in (1, 2):
            break

        option_name = first.get("name")
        if option_name:
            path_parts.append(str(option_name))

        current_options = first.get("options") or []

    for option in current_options:
        if isinstance(option, dict) and "value" in option:
            arg_values.append(option["value"])

    if not arg_values and ctx.options:
        arg_values = list(ctx.options.values())

    fallback_name = getattr(ctx.command, "qualified_name", ctx.command.name)
    return " ".join(path_parts).strip() or fallback_name, arg_values


@bot.check
async def tutorial_check(ctx):
    if ctx.command is None or ctx.command.name in ["helloVeyra", "help"]:
        return True

    # 🚨 normalize args for prefix vs slash
    if isinstance(ctx, Context):
        # prefix commands: [self, ctx, *user_args]
        content = ctx.message.content
        parts = content.split()
        command_name = getattr(ctx.command, "qualified_name", ctx.command.name)
        args = parts[1:]  # everything after command
    elif isinstance(ctx, ApplicationContext):
        command_name, args = _extract_slash_command_path_and_args(ctx)
    else:
        command_name = getattr(ctx.command, "qualified_name", ctx.command.name)
        args = []

    blocked = await tutorial_guard(
        ctx,
        command_name,
        args
    )

    if blocked:
        raise commands.CheckFailure("Blocked by tutorial")

    return True


# ─── EVENTS ───────────────────────────────────────────────────────

@bot.event
async def on_ready():
    """Run background jobs and log when the bot is ready."""
    print("veyra online")
    started_scheduler = False
    # Keep preparation and start together before any awaits in this handler.
    if not scheduler.running:
        try:
            prepare_daily_shops()
            schedule_jobs(bot)
            scheduler.start()
        except Exception:
            logger.exception("Failed to start the scheduler")
        else:
            started_scheduler = True

    try:
        await bot.sync_commands()
    except Exception:
        logger.exception("Failed to synchronize slash commands")

    try:
        await create_inv_cache(bot)
    except Exception:
        logger.exception("Failed to cache guild invites")

    if started_scheduler:
        try:
            await send_lottery(bot, 10)
        except Exception:
            logger.exception("Failed to post initial lottery announcement")

    try:
        if ENABLE_TALK_TO_VEYRA:
            await brain.start()
            if await brain.is_available():
                logger.info("Conversation model is reachable at %s", brain.endpoint)
            else:
                logger.error("Conversation model is not reachable at %s", brain.endpoint)
        logger.info(f"✅ Veyra is online as {bot.user}")
    except Exception as e:
        logger.error(f"Error during on_ready: {e}", exc_info=True)

@bot.event
async def on_member_join(member):
    await handle_member_join(bot, member)
    channel = discord.utils.get(member.guild.text_channels, name='welcum')
    if channel:
        embed = greet(member.display_name)
        await channel.send(content=member.mention, embed=embed)

@bot.event
async def on_message(message):
    """Handle custom message logic (inline commands, EXP system, etc.)."""
    if message.author.bot:
        return

    msg_lower = message.content.lower()
    # Fuzzy command correction
    if msg_lower.startswith("!"):
        raw_cmd = msg_lower[1:].split(" ")[0]  # text after !
        closest = get_closest_command(raw_cmd)

        if closest and closest != raw_cmd:
            fixed_message = f"!{closest}" + message.content[len(raw_cmd)+1:]

            class ModifiedMessage(discord.Message):
                def __init__(self, original, new_content):
                    self._original = original
                    self._new_content = new_content

                @property
                def content(self):
                    return self._new_content

                def __getattr__(self, attr):
                    return getattr(self._original, attr)

            modified = ModifiedMessage(message, fixed_message)
            ctx = await bot.get_context(modified)
            if random.random() < 0.24:
                response = create_response("typo", 1, typo = raw_cmd, correct = closest)
                await ctx.send(response)

            await bot.invoke(ctx)
            return
    if (
        ENABLE_TALK_TO_VEYRA
        and message.channel.id == 1437565988966109318
        and (bot.user in message.mentions or "veyra" in msg_lower)
        and msg_lower != "!helloveyra"
    ):
        if not is_user(message.author.id):
            await message.reply("Use `!helloVeyra` first. I don't talk to strangers.")
            return

        async with message.channel.typing():
            await asyncio.sleep(random.uniform(0.5, 2))
            user = build_chat_user(message.author.id, message.author.display_name)
            msg_history = await fetch_channel_msgs(message.channel, bot_id=bot.user.id)

            # Generate reply
            try:
                reply = await handle_user_message(
                    message.content,
                    user,
                    msg_history
                )
            except ConversationServiceError as exc:
                logger.error("talk-to-Veyra request failed: %s", exc)
                reply = "Not in mood to talk right now. come back later?"

        if reply:
            await message.reply(reply)
        return


    # An explicit prefix command takes precedence over commands mentioned in its arguments.
    if not msg_lower.startswith("!"):
        for match in INLINE_COMMAND_PATTERN.finditer(message.content):
            command_name = match.group(1).lower()
            if command_name not in INLINE_COMMANDS:
                continue

            try:
                suffix = message.content[match.end():]
                if suffix and not suffix[0].isspace():
                    suffix = ""
                new_content = f"!{command_name}{suffix}"

                # Use a normal command context so inline commands run the existing checks.
                class ModifiedMessage(discord.Message):
                    def __init__(self, original, new_content):
                        self._original = original
                        self._new_content = new_content

                    @property
                    def content(self):
                        return self._new_content

                    def __getattr__(self, attr):
                        return getattr(self._original, attr)

                modified = ModifiedMessage(message, new_content)
                ctx = await bot.get_context(modified)
                await bot.invoke(ctx)
                return
            except Exception as e:
                logger.error(f"Error invoking inline command '{command_name}': {e}", exc_info=True)
                # Do not swallow the message, continue processing

    await bot.process_commands(message)

    # Give EXP for chatting
    if is_user(message.author.id):
        try:
            ctx = await bot.get_context(message)
            await chatexp(ctx)
        except Exception as e:
            logger.error(f"Error processing chatexp for user {message.author.id}: {e}", exc_info=True)


# ─── LOAD COGS ────────────────────────────────────────────────────

cogs_list = [
    'games',
    'profile',
    'exp',
    'error_handler',
    'economy',
    'inventory',
    'shop',
    'lootbox',
    'marketplace',
    'gambling',
    'battle',
    "crafting",
    "jobs",
    "upgrades"
]

failed_cogs = []
for cog in cogs_list:
    try:
        bot.load_extension(f'cogs.{cog}')
    except Exception:
        failed_cogs.append(cog)
        logger.exception("Failed to load cog %s", cog)
    else:
        logger.info("Loaded cog %s", cog)

loaded_count = len(cogs_list) - len(failed_cogs)
print(f"Loaded {loaded_count}/{len(cogs_list)} required cogs", flush=True)
if failed_cogs:
    logger.critical("Aborting startup because required cogs failed to load (%s)", ", ".join(failed_cogs))
    sys.exit(1)


# ─── START BOT ────────────────────────────────────────────────────

try:
    bot.run(TOKEN)
except Exception as e:
    logger.critical(f"Bot failed to start: {e}", exc_info=True)
    sys.exit(1)
