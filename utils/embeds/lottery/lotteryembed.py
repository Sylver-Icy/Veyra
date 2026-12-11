import discord
from discord.ui import View, Button

from services.game_events_services import create_game_event
from services.lottery_services import (
    LotteryRoundClosedError,
    create_ticket,
    get_lottery_result,
    get_lottery_stats,
)
from services.economy_services import add_gold
from services.users_services import update_biggest_lottery_win
from utils.custom_errors import UserNotRegisteredError

from utils.emotes import GOLD_EMOJI


class LotteryButton(View):
    def __init__(self, round_id: int, ticket_price: int):
        super().__init__(timeout=None)
        self.round_id = round_id
        self.children[0].label = f"🎟️ Buy Ticket {ticket_price}"

    @discord.ui.button(label="🎟️ Buy Ticket", style=discord.ButtonStyle.green)
    async def buy_ticket(self, _button: Button, interaction: discord.Interaction):
        try:
            ticket_id = create_ticket(interaction.user.id, self.round_id)
        except LotteryRoundClosedError:
            await interaction.response.send_message(
                "This lottery round has closed. Look for the latest lottery post.", ephemeral=True
            )
            return
        except UserNotRegisteredError:
            await interaction.response.send_message(
                f"{interaction.user.mention} you need to use `!helloVeyra` first to participate in the lottery."
            )
            return

        if ticket_id == 0:
            await interaction.response.send_message(
                f"❌ {interaction.user.mention} you don’t have enough gold to buy a lottery ticket. Maybe ask your friends to send some?"
            )
        else:
            tickets_sold, prize_pool = get_lottery_stats(self.round_id)
            await interaction.response.send_message(
                f"✅ You bought a ticket, <@{interaction.user.id}>! Your ticket number is `{ticket_id}`.\n 🎫 Tickets Sold: {tickets_sold}\nTotal Prize Pool: {prize_pool}{GOLD_EMOJI}"
            )


def create_lottery_embed(round_id: int, ticket_price: int):
    embed = discord.Embed(
        title="🎰 Veyra’s Lottery",
        description="Feeling lucky? Wanna try your luck?\nPress the button below to buy a ticket!",
        color=discord.Color.gold(),
    )
    view = LotteryButton(round_id, ticket_price)
    return embed, view


def create_result_embed(round_id: int):
    result = get_lottery_result(round_id)
    if not result:
        embed = discord.Embed(
            title="🎟️ Lottery Results",
            description="No tickets were purchased this round.",
            color=discord.Color.dark_grey()
        )
        return embed, None


    winner_id, ticket_id, prize, participants = result
    embed = discord.Embed(
        title="🎉 Lottery Winner 🎊",
        description=f"The winning ticket number is **{ticket_id}**!\nOwned by <@{winner_id}>.",
        color=discord.Color.red()
    )

    embed.add_field(name=f"Congratulations on winning {prize} {GOLD_EMOJI}", value="Your winnings have been deposited")
    add_gold(winner_id, prize)
    update_biggest_lottery_win(winner_id, prize)

    winner_ticket_count = participants[winner_id]
    create_game_event(
        winner_id,
        "lottery_win",
        f"Won the lottery with {winner_ticket_count} ticket(s) and pocketed {prize} gold.",
        {
            "ticket_id": ticket_id,
            "ticket_count": winner_ticket_count,
            "prize": prize,
        },
    )

    for user_id, ticket_count in participants.items():
        if user_id == winner_id:
            continue
        create_game_event(
            user_id,
            "lottery_loss",
            f"Bought {ticket_count} lottery ticket(s) and still lost the draw.",
            {
                "ticket_count": ticket_count,
                "prize_pool": prize,
                "winning_ticket": ticket_id,
            },
        )

    return embed, winner_id
