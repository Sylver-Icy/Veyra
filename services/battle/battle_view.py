# services/discord_battle/battle_view.py
import asyncio

import discord
from discord.ui import View, button, Button

from services.battle.constants import VALID_STANCES

VALID_MOVES = VALID_STANCES
NO_SPELL_EQUIPPED_MESSAGE = "You don't have a spell equipped. Pick another move before time runs out."

class BattleRoundView(View):
    """
    Collects moves from exactly two players by buttons.
    - Allows only the two specified user IDs.
    - Each user can lock exactly one move.
    - View stops automatically when both locked.
    """
    def __init__(
        self,
        p1_id: int,
        p2_id: int,
        timeout: float = 50.0,
        spellless_user_ids: set[int] | None = None,
    ):
        super().__init__(timeout=timeout)
        self.p1_id = p1_id
        self.p2_id = p2_id
        self.moves: dict[int, str] = {}  # {user_id: move}
        self.spellless_user_ids = spellless_user_ids or set()

    async def _handle_move(self, interaction: discord.Interaction, move: str):
        uid = interaction.user.id
        if uid not in (self.p1_id, self.p2_id):
            await interaction.response.send_message("Not your duel, chief.", ephemeral=True)
            return

        if uid in self.moves:
            await interaction.response.send_message("You already locked your move.", ephemeral=True)
            return

        if move == "cast" and uid in self.spellless_user_ids:
            await interaction.response.send_message(NO_SPELL_EQUIPPED_MESSAGE, ephemeral=True)
            return

        self.moves[uid] = move
        await interaction.response.send_message(f"Locked **{move}** ✅", ephemeral=True)

        # Stop early once both decided
        if self.p1_id in self.moves and self.p2_id in self.moves:
            self.stop()

    @button(label="⚔️ Attack", style=discord.ButtonStyle.primary)
    async def btn_attack(self, button: Button, interaction: discord.Interaction):
        await self._handle_move(interaction, "attack")

    @button(label="🛡️ Block", style=discord.ButtonStyle.secondary)
    async def btn_block(self, button: Button, interaction: discord.Interaction):
        await self._handle_move(interaction, "block")

    @button(label="🔁 Counter", style=discord.ButtonStyle.secondary)
    async def btn_counter(self, button: Button, interaction: discord.Interaction):
        await self._handle_move(interaction, "counter")

    @button(label="💧 Recover", style=discord.ButtonStyle.success)
    async def btn_recover(self, button: Button, interaction: discord.Interaction):
        await self._handle_move(interaction, "recover")

    @button(label="🔮 Cast", style=discord.ButtonStyle.success)
    async def btn_cast(self, button: Button, interaction: discord.Interaction):
        await self._handle_move(interaction, "cast")

    async def on_timeout(self):
        # When timeout hits, just stop; the orchestrator decides penalties
        self.stop()

class PvEBattleRoundView(View):
    """
    PvE version of BattleRoundView.
    Collects ONE move from the player, then auto-injects Veyra's move via AI.
    """
    def __init__(
        self,
        player_id: int,
        veyra_id: int,
        ai_controller,
        timeout: float = 50.0,
        spellless_user_ids: set[int] | None = None,
    ):
        super().__init__(timeout=timeout)
        self.player_id = player_id
        self.veyra_id = veyra_id
        self.ai_controller = ai_controller
        self.moves: dict[int, str] = {}
        self.spellless_user_ids = spellless_user_ids or set()

    async def _handle_player_move(self, interaction: discord.Interaction, move: str):
        uid = interaction.user.id
        if uid != self.player_id:
            await interaction.response.send_message("Not your fight.", ephemeral=True)
            return

        if uid in self.moves:
            await interaction.response.send_message("You already locked your move.", ephemeral=True)
            return

        if move == "cast" and uid in self.spellless_user_ids:
            await interaction.response.send_message(NO_SPELL_EQUIPPED_MESSAGE, ephemeral=True)
            return

        self.moves[self.player_id] = move

        veyra_move = self.ai_controller.choose_move()
        self.moves[self.veyra_id] = veyra_move

        await interaction.response.send_message(
            f"Locked **{move}** ✅\nYour opponent has locked in too.",
            ephemeral=True
        )

        self.stop()

    @button(label="⚔️ Attack", style=discord.ButtonStyle.primary)
    async def btn_attack(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "attack")

    @button(label="🛡️ Block", style=discord.ButtonStyle.secondary)
    async def btn_block(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "block")

    @button(label="🔁 Counter", style=discord.ButtonStyle.secondary)
    async def btn_counter(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "counter")

    @button(label="💧 Recover", style=discord.ButtonStyle.success)
    async def btn_recover(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "recover")

    @button(label="🔮 Cast", style=discord.ButtonStyle.success)
    async def btn_cast(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "cast")

    async def on_timeout(self):
        self.stop()


class TutorialBattleRoundView(View):
    """
    Guided one-player lesson view.

    The player must press the scripted move for the current lesson. Other moves
    return an ephemeral nudge and do not lock the round.
    """
    def __init__(
        self,
        player_id: int,
        veyra_id: int,
        required_move: str,
        veyra_move: str,
        required_label: str,
        timeout: float,
    ):
        # Pycord's built-in timer also resets when a bystander presses a button.
        super().__init__(timeout=None)
        self.inactivity_seconds = timeout
        self._inactivity_timer: asyncio.Timeout | None = None
        self.player_id = player_id
        self.veyra_id = veyra_id
        self.required_move = required_move
        self.veyra_move = veyra_move
        self.required_label = required_label
        self.moves: dict[int, str] = {}

    async def wait_for_move(self) -> None:
        try:
            async with asyncio.timeout(self.inactivity_seconds) as timer:
                self._inactivity_timer = timer
                await self.wait()
        except TimeoutError:
            pass
        finally:
            self._inactivity_timer = None
            self.stop()

    def _disable_buttons(self):
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True

    async def _handle_player_move(self, interaction: discord.Interaction, move: str):
        uid = interaction.user.id
        if uid != self.player_id:
            await interaction.response.send_message("Not your lesson.", ephemeral=True)
            return

        if uid in self.moves:
            await interaction.response.send_message("You already locked your move.", ephemeral=True)
            return

        if self.is_finished():
            await interaction.response.send_message("This lesson's over. Try `/tutorial battle` again.", ephemeral=True)
            return

        if move != self.required_move:
            if self._inactivity_timer is not None:
                loop = asyncio.get_running_loop()
                self._inactivity_timer.reschedule(loop.time() + self.inactivity_seconds)
            await interaction.response.send_message(
                f"Not yet. You're learning rn; experiment later. Press **{self.required_label}**.",
                ephemeral=True,
            )
            return

        self.moves[self.player_id] = move
        self.moves[self.veyra_id] = self.veyra_move
        self._disable_buttons()
        self.stop()
        await interaction.response.send_message(f"Locked **{self.required_label}** ✅", ephemeral=True)

    @button(label="⚔️ Attack", style=discord.ButtonStyle.primary)
    async def btn_attack(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "attack")

    @button(label="🛡️ Block", style=discord.ButtonStyle.secondary)
    async def btn_block(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "block")

    @button(label="🔁 Counter", style=discord.ButtonStyle.secondary)
    async def btn_counter(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "counter")

    @button(label="💧 Recover", style=discord.ButtonStyle.success)
    async def btn_recover(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "recover")

    @button(label="🔮 Cast", style=discord.ButtonStyle.success)
    async def btn_cast(self, button: Button, interaction: discord.Interaction):
        await self._handle_player_move(interaction, "cast")
