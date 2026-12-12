import asyncio
import json
import logging
from pathlib import Path

import discord
from discord.ext.commands import Bot

from database.sessionmaker import Session
from models.users_model import User
from utils.embeds.notif.notificationembed import build_notification_embed


logger = logging.getLogger(__name__)
_NOTIF_CACHE = None


def notif_enabled(user_id: int, session):
    user = session.get(User, user_id)
    return bool(user and user.notif)


def disable_notif(user_id: int):
    with Session() as session:
        user = session.get(User, user_id)
        user.notif = False
        session.commit()


def _notification_enabled(user_id: int):
    with Session() as session:
        return notif_enabled(user_id, session)


async def send_notification(bot: Bot, user_id: int, notif_key: str, *, preference_checked: bool = False):
    global _NOTIF_CACHE

    try:
        if not preference_checked and not await asyncio.to_thread(_notification_enabled, user_id):
            return

        if _NOTIF_CACHE is None:
            notif_path = Path(__file__).parent.parent / "utils/embeds/notif/notifcation.json"
            with open(notif_path, "r", encoding="utf-8") as f:
                _NOTIF_CACHE = json.load(f)

        data = _NOTIF_CACHE.get(notif_key)
        if data is None:
            return

        embed, view = build_notification_embed(data)
        user = await bot.fetch_user(user_id)
        if user is not None:
            await user.send(embed=embed, view=view)
    except (discord.Forbidden, discord.NotFound):
        return
    except Exception:
        logger.exception("Failed to send %s notification to user %s", notif_key, user_id)
