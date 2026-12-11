import discord

from domain.refferals.rules import INVITE_QUALIFYING_LEVEL, INVITE_REWARDS
from utils.embeds.refferalembed import build_progress_bar
from utils.emotes import CHIP_EMOJI


NAMES_PER_PAGE = 10


def _reward_line(milestone: int) -> str:
    reward = INVITE_REWARDS[milestone]
    if reward["type"] == "role":
        return f"**{reward['name']}**"
    if reward["type"] == "Chips":
        return f"**{reward['amount']}** {CHIP_EMOJI}"
    return f"**{reward['amount']}x {reward['type']}**"


def build_referral_dm_pages(
    invited_names: list[str],
    milestones: list[int],
    successful_invites: int,
    *,
    role_pending: bool,
) -> list[discord.Embed]:
    """Build gold reward cards for the inviter's latest batch of qualified friends."""
    milestones_in_order = sorted(INVITE_REWARDS)
    next_milestone = next((tier for tier in milestones_in_order if tier > successful_invites), None)
    title = "🎉 Yooooo! Your friends made it!"
    description = "Look who’s bringing the good ones over~ Hehe, I’m glad you did 💖"

    if next_milestone is not None:
        remaining = next_milestone - successful_invites
        progress = (
            f"{build_progress_bar(successful_invites, next_milestone)}\n"
            f"{_reward_line(next_milestone)} is up next. "
            f"Just **{remaining}** more and it’s yours~"
        )
    elif role_pending:
        progress = (
            f"Last tier unlocked! {_reward_line(milestones_in_order[-1])} is next. "
            "Gimme a sec to get Discord to behave"
        )
    else:
        title = "👑 Look at you, maxing out my referrals!"
        description = "Okay okay, you can brag a little. I’m really glad you brought them here 💖"
        progress = "████████████ Maxed out. You cooked!!"

    summary = discord.Embed(title=title, description=description, color=discord.Color.gold())
    if milestones:
        summary.add_field(
            name="Hehe, here’s your reward",
            value="\n".join(_reward_line(tier) for tier in milestones),
            inline=False,
        )
    summary.add_field(name="Successful referrals", value=f"**{successful_invites}**", inline=True)
    summary.add_field(name="What’s next?", value=progress, inline=False)

    names = [discord.utils.escape_mentions(discord.utils.escape_markdown(name)) for name in invited_names]
    pages = [summary]
    for start in range(0, len(names), NAMES_PER_PAGE):
        names_page = discord.Embed(
            title=f"Look who hit Lv. {INVITE_QUALIFYING_LEVEL}",
            color=discord.Color.gold(),
        )
        names_page.description = "\n".join(f"• {name}" for name in names[start:start + NAMES_PER_PAGE])
        pages.append(names_page)

    return pages
