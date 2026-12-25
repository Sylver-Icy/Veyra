from contextlib import suppress

import discord
from discord.ui import View, button, Button


class BattleRequestView(View):
    def __init__(self, challenger: discord.User, target: discord.User):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.target = target
        self.accepted = None

    async def _answer(self, interaction: discord.Interaction, accepted: bool):
        action = "accept" if accepted else "reject"
        if interaction.user.id != self.target.id:
            await interaction.response.send_message(f"You can't {action} someone else's challenge!", ephemeral=True)
            return
        if self.accepted is not None or self.is_finished():
            await interaction.response.send_message("That challenge is already closed.", ephemeral=True)
            return

        self.accepted = accepted
        for child in self.children:
            child.disabled = True
        self.stop()
        emoji = "✅" if accepted else "❌"
        with suppress(discord.HTTPException):
            await interaction.response.edit_message(
                content=f"{emoji} {self.target.mention} {action}ed {self.challenger.mention}'s challenge.", view=self,
            )

    @button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, button: Button, interaction: discord.Interaction):
        await self._answer(interaction, True)

    @button(label="Reject", style=discord.ButtonStyle.danger)
    async def reject(self, button: Button, interaction: discord.Interaction):
        await self._answer(interaction, False)


def _wager_summary(bet: int) -> str:
    if not bet:
        return "⚔️ **Free match** • No gold changes hands."
    # Match SettlementService.resolve_pvp, including whole-gold rounding.
    payout = int((bet * 2) * 0.9)
    return f"💰 **Bet per player** • {bet} gold\n🏆 **Winner payout after fees** • {payout} gold"


async def send_battle_challenge(ctx, challenger_id: int, target_id: int, bet_amount: int):
    """
    Sends a 1v1 battle request embed with accept/reject buttons using Pycord.
    """
    challenger = await ctx.bot.fetch_user(challenger_id)
    target = await ctx.bot.fetch_user(target_id)

    embed = discord.Embed(
        title="⚔️ 1v1 Battle Challenge",
        description=(
            f"*Warrior* {target.name}, **{challenger.name}** has challenged you to a duel!\n\n"
            f"{_wager_summary(bet_amount)}\n\n"
            f"Do you accept this challenge?"
        ),
        color=discord.Color.blurple()
    )
    embed.set_footer(text="You have 60 seconds to respond.")

    view = BattleRequestView(challenger, target)
    try:
        msg = await ctx.respond(content=f"<@{target_id}>", embed=embed, view=view)
        await view.wait()
    finally:
        view.stop()

    if view.accepted is None:
        with suppress(discord.HTTPException):
            if isinstance(msg, discord.WebhookMessage):
                await msg.edit(content="⏰ Challenge timed out.", view=None)
            else:
                await msg.edit_original_response(content="⏰ Challenge timed out.", view=None)
    return view.accepted


def build_match_found_embed(opponent_name: str, bet_amount: int, channel_id: int) -> discord.Embed:
    title = "⚔️ Match Found!"
    desc = (
        f"You were matched with **<@{opponent_name}>**.\n"
        f"{_wager_summary(bet_amount)}\n\n"
        f"📍 Head to <#{channel_id}> and press **Accept** within 60 seconds. ⏳"
    )

    embed = discord.Embed(
        title=title,
        description=desc,
        color=discord.Color.blurple()
    )
    embed.set_footer(text="Time is ticking…")
    return embed


def build_removed_from_queue_embed(reason: str) -> discord.Embed:
    title = "🚫 Removed From Queue"
    desc = f"You were removed from the battle queue.\n\n📄 **Reason:** {reason}"

    embed = discord.Embed(
        title=title,
        description=desc,
        color=discord.Color.red()
    )
    embed.set_footer(text="Use /open_to_battle to queue again.")
    return embed


MOVE_EMOJI = {
    "attack": "⚔️",
    "block": "🛡️",
    "counter": "🔁",
    "recover": "💧",
    "cast": "🔮",
}

def _stat_line(p) -> str:
    return f"HP **{max(p.hp, 0)}** | ATK **{max(p.attack, 0)}** | DEF **{max(p.defense, 0)}** | SPD **{max(p.speed, 0)}** | MANA **{max(p.mana, 0)}**"

def build_round_embed(
    round_num: int, p1, p2, challenger_name: str, target_name: str,
    *, instructions: str = "Choose your move within **50s** — or bleed **25 HP** to hesitation. ⏳",
) -> discord.Embed:
    title = f"🎬 Round {round_num} — The Duel Begins"
    desc = (
        f"**{challenger_name}** and **{target_name}** step back into stance.\n"
        f"{instructions}\n\n"
        f"— — — — — — — — — — — —\n"
        f"**{challenger_name}** → {_stat_line(p1)}\n"
        f"**{target_name}** → {_stat_line(p2)}"
    )

    embed = discord.Embed(title=title, description=desc, color=discord.Color.blurple())
    embed.set_footer(text="Lock your move with the buttons below.")
    return embed

def _move_line(user_name: str, move: str | None, timed_out: bool) -> str:
    if timed_out:
        return f"⌛ **{user_name}** ran out of time! Auto-Attack and **-25 HP**."
    if move is None:
        return f"… **{user_name}** stands uncertain."
    emoji = MOVE_EMOJI.get(move, "❔")
    phrases = {
        "attack": f"{emoji} **{user_name}** lunges in with a vicious strike!",
        "block":  f"{emoji} **{user_name}** braces, shield up and eyes sharp.",
        "counter":f"{emoji} **{user_name}** baits the hit — ready to snap back!",
        "recover":f"{emoji} **{user_name}** steadies their breath, drawing in focus.",
        "cast":   f"{emoji} **{user_name}** weaves mana — a spell crackles to life!",
    }
    return phrases.get(move, f"{emoji} **{user_name}** acts…")

def build_result_embed(
    round_num: int,
    challenger_name: str, target_name: str,
    move_p1: str | None, move_p2: str | None,
    result_text: str,
    p1_timed_out: bool, p2_timed_out: bool,
) -> discord.Embed:
    title = f"🎬 Round {round_num} — Resolution"
    top = (
        f"{_move_line(challenger_name, move_p1, p1_timed_out)}\n"
        f"{_move_line(target_name, move_p2, p2_timed_out)}\n"
        "---------------------------- \n"
    )
    bot = f"\n💥 **Clash Report:** {result_text}\n"


    embed = discord.Embed(
        title=title,
        description=top + bot,
        color=discord.Color.purple()
    )
    embed.set_footer(text="Watch your HP and mana, warrior.")
    return embed

def build_final_embed(winner_name: str | None, loser_name: str | None, bet: int, both_dead: bool = False) -> discord.Embed:
    if both_dead:
        title = "☠️ Double KO — No Survivors"
        desc = "Both warriors fall in the same breath. The arena falls silent."
        if bet:
            desc += "\n\n💸 No winner. Both stakes vanish into the void."
        color = discord.Color.dark_gray()
    elif winner_name is None:
        title = "⚠️ Duel Concluded"
        desc = "The battle has ended unexpectedly."
        color = discord.Color.orange()
    else:
        title = "🏆 VICTORY!"
        desc = (
            f"**{winner_name}** triumphs in a glorious 1v1!\n"
            f"⚰️ **{loser_name}** falls where they stood."
        )
        if bet:
            desc += f"\n\n{_wager_summary(bet)}"
        color = discord.Color.gold()

    embed = discord.Embed(title=title, description=desc, color=color)
    embed.set_footer(text="GG. Train harder, come back sharper.")
    return embed
