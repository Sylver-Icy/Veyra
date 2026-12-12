"""profile.py

Profile + onboarding commands.

This cog covers:
- `!helloVeyra`: ask to become friends and register a player
- `/tutorial`: choose an optional tutorial
- `/help`: show help embed UI
- `/commandhelp`: show info about a specific command
- `/details`: show JSON-backed docs pages (topic based)
- `/introduction`: opens intro modal
- `/profile`: shows user profile embed with pagination

This file intentionally stays as a command/UI layer. Business logic lives in
`services/*`.
"""

import asyncio

import discord

from discord.ext import commands

from services.friendship_services import check_friendship
from services.response_services import create_response
from services.users_services import add_user, get_user_profile, is_user
from services.refferal_services import get_referral_card_data
from services.battle.tutorial_battle_services import start_tutorial_battle
from services.tutorial_services import TutorialType

from domain.guild.commands_policies import non_spam_command


from utils.embeds.help.helpembed import (
    get_command_info_embed,
    get_all_commandhelp_options,
    get_help_embed,
    get_json_pages_embed,
)
from utils.embeds.profileembed import ProfilePagerView, build_profile_embed_page_1
from utils.embeds.refferalembed import build_referral_card

from utils.models.intromodel import create_intro_modal


TUTORIAL_STARTERS = {TutorialType.BATTLE: start_tutorial_battle}


def _commandhelp_autocomplete(ctx: discord.AutocompleteContext):
    query = (ctx.value or "").lower().strip()
    options = get_all_commandhelp_options()
    if query:
        options = [opt for opt in options if query in opt.lower()]
    return options[:25]


class Profile(commands.Cog):
    """User profile + onboarding commands."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._pending_signups: set[int] = set()

    @commands.command()
    @non_spam_command()
    async def helloVeyra(self, ctx: commands.Context):
        """Become friends with Veyra or check your friendship."""

        user_id = ctx.author.id
        user_name = ctx.author.name

        if is_user(user_id):
            try:
                title, progress = check_friendship(user_id)
            except Exception:
                # Keep the command usable even if an old friendship row is in a
                # bad state; default to a safe baseline instead of crashing.
                title, progress = "Stranger", 0.0

            if title == "Veyra's favourite 💖":
                response = create_response(
                    "friendship_check", 4, user=user_name, title=title, progress=progress
                )
            elif title in ("Stranger", "Acquaintance", "Casual"):
                response = create_response(
                    "friendship_check", 1, user=user_name, title=title, progress=progress
                )
            elif title in ("Friend", "Close Friend"):
                response = create_response(
                    "friendship_check", 2, user=user_name, title=title, progress=progress
                )
            else:
                response = create_response(
                    "friendship_check", 3, user=user_name, title=title, progress=progress
                )

            await ctx.send(response)
            return

        if user_id in self._pending_signups:
            await ctx.send("You haven't replied to my last message. YOU WANNA BE FRIENDS WITH ME OR NOT?")
            return

        def check(message):
            return (
                message.author == ctx.author and message.channel == ctx.channel
                and message.content.strip().lower() in {"yes", "no"}
            )

        self._pending_signups.add(user_id)
        try:
            await ctx.send("Hy there wanna be frnds with me? (Yes/No)")
            try:
                reply = await self.bot.wait_for("message", check=check, timeout=30)
            except asyncio.TimeoutError:
                await ctx.send(f"Too slow ig you don't wanna be frnds {user_name}")
                return

            if reply.content.strip().lower() == "no":
                await ctx.send("Go fuck yourself 😇")
                return

            if not add_user(user_id, user_name):
                await ctx.send("Something broke while making your profile (maybe too ugly?). Try `!helloVeyra` again.")
                return

            await ctx.send(
                "Yay! Here keep these bags of gold as a gift for our new friendship ^^\n"
                "Here, take this flower from me too:3\n"
                "Use `/help` to see what we can do together!"
            )
        finally:
            self._pending_signups.discard(user_id)

    @commands.slash_command(description="Pick a tutorial to play with Veyra.")
    @non_spam_command()
    @discord.option(
        "tutorial_type", description="What do you want to learn?",
        choices=[discord.OptionChoice(name=tutorial.value.title(), value=tutorial.value)
                 for tutorial in TUTORIAL_STARTERS],
    )
    async def tutorial(self, ctx: discord.ApplicationContext, tutorial_type: str):
        await TUTORIAL_STARTERS[TutorialType(tutorial_type)](ctx, ctx.author)

    # -----------------------------
    # Help / Docs
    # -----------------------------
    @commands.slash_command(description="Show the help menu.")
    @commands.cooldown(1, 25, commands.BucketType.user)
    @non_spam_command()
    async def help(self, ctx):
        """Show help embed + interactive view."""
        embed, view = get_help_embed(ctx.author)
        await ctx.respond(embed=embed, view=view)

    @commands.slash_command(description="Get detailed help for a specific command.")
    @commands.cooldown(1, 5, commands.BucketType.user)
    @non_spam_command()
    @discord.option(
        "command_name",
        description="Choose a command",
        required=True,
        autocomplete=discord.utils.basic_autocomplete(_commandhelp_autocomplete),
    )
    async def commandhelp(self, ctx: discord.ApplicationContext, command_name: str):
        """Slash helper for command documentation."""
        embed = get_command_info_embed(command_name)
        await ctx.respond(embed=embed)

    @commands.slash_command(description="Show feature details for a topic.")
    @discord.option(
        "topic",
        description="Choose a help topic",
        required=True,
        choices=[
            "Battle",
            "Quests",
            "Jobs",
            "Loadout",
            "Race",
            "Smelting",
            "Inventory",
            "Gambling",
            "Loan",
            "Alchemy",
            "Potions"
        ]
    )
    async def details(self, ctx: discord.ApplicationContext, topic: str):
        """Show feature docs pages for a topic."""
        embed, view = get_json_pages_embed(ctx.author, topic.lower())
        msg = await ctx.respond(embed=embed, view=view)

        if view:
            view.message = msg

    # -----------------------------
    # Introduction
    # -----------------------------
    @commands.slash_command(description="Introduce yourself to the server.")
    @non_spam_command()
    async def introduction(self, ctx):
        """Open the introduction modal."""
        modal = create_intro_modal(ctx.author)
        await ctx.send_modal(modal)

    # -----------------------------
    # Profile
    # -----------------------------
    @commands.slash_command(description="View your profile.")
    @commands.cooldown(1, 250, commands.BucketType.user)
    @non_spam_command()
    async def profile(self, ctx):
        """Show the user's profile with pagination."""
        profile = get_user_profile(ctx.author.id)
        view = ProfilePagerView(profile=profile, author_id=ctx.author.id)
        await ctx.respond(embed=build_profile_embed_page_1(profile), view=view)


    @commands.slash_command(description="Track your invites and rewards")
    @commands.cooldown(1, 250, commands.BucketType.user)
    @non_spam_command()
    async def invite(self, ctx):
        user_id = ctx.author.id
        username = ctx.author.name

        data = get_referral_card_data(user_id)

        embed = build_referral_card(
            username=username,
            total_invites=data["total_invites"],
            successful_invites=data["successful_invites"],
            current_milestone=data["current_milestone"],
            next_milestone=data["next_milestone"],
            next_reward_name=data["next_reward_name"],
        )

        await ctx.respond(embed=embed)

def setup(bot: commands.Bot):
    """Discord.py extension entrypoint."""
    bot.add_cog(Profile(bot))
