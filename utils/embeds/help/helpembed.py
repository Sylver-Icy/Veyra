import discord

import os, json

_HELP_JSON_CACHE = {}

def load_json(path: str):
    if path not in _HELP_JSON_CACHE:
        with open(path, "r", encoding="utf-8") as f:
            _HELP_JSON_CACHE[path] = json.load(f)
    return _HELP_JSON_CACHE[path]


def _normalize_command_key(command_name: str) -> str:
    """Normalize command input so users can pass with or without ! or /."""
    key = (command_name or "").strip().lower()
    if key.startswith("/") or key.startswith("!"):
        key = key[1:]
    return " ".join(key.split())


def _command_data():
    return load_json(os.path.join(os.path.dirname(__file__), "helpdata", "commandsinfo.json"))


def get_usage(command_name: str) -> str:
    return _command_data()[_normalize_command_key(command_name)]["usage"]


def get_all_commandhelp_options(query: str = "") -> list[str]:
    query = _normalize_command_key(query)
    return sorted(key for key in _command_data() if query in key)


PINK = discord.Color.from_rgb(229, 138, 168)

# every /help category and the commands in it, their short text comes from commandsinfo.json
HELP_MENU = [
    ("👋", "Getting started", "Join, quests and your profile",
     ["helloveyra", "quest", "profile", "check", "tutorial", "invite", "introduction"]),
    ("💼", "Jobs and gold", "Earn it, send it, flex it",
     ["work", "check wallet", "transfer_gold", "leaderboard"]),
    ("🛒", "Shop and market", "Buy, sell and trade",
     ["shop", "buy", "sell", "loadmarketplace", "buy_from_marketplace", "create_listing", "delete_listing", "find_item"]),
    ("🎒", "Items and crafting", "Loot, potions and upgrades",
     ["check inventory", "info", "use", "open", "transfer_item", "smelt", "brew", "unlock", "upgrade"]),
    ("⚔️", "Battle", "Fight players or the campaign",
     ["battle", "open_to_battle", "campaign", "loadout"]),
    ("🎲", "Casino and games", "Chips, races and Wordle",
     ["casino", "buychips", "cashout", "gamble", "start_race", "bet", "play", "flipcoin", "solve_wordle", "wordle_hint"]),
]


def _command_label(bot, key: str) -> str:
    usage = _command_data()[key]["usage"].split(" <")[0].split(" [")[0]
    if usage.startswith("/"):
        command = bot.get_application_command(usage[1:])
        # makes the command tappable, groups like /work can't be
        if isinstance(command, discord.SlashCommand) and command.qualified_id:
            return command.mention
    return f"`{usage}`"


class HelpView(discord.ui.DesignerView):
    def __init__(self, user: discord.User, bot):
        super().__init__(timeout=300, disable_on_timeout=True)
        self.user = user
        self.bot = bot
        self.menu = discord.ui.Select(placeholder="What do you want to do?")
        self.menu.callback = self.pick_category
        self.show_home()

    def _show(self, heading: str, lines: list[str], picked: int = -1):
        options = [
            discord.SelectOption(label=name, value=str(i), emoji=emoji, default=i == picked)
            for i, (emoji, name, _, _) in enumerate(HELP_MENU)
        ]
        if picked >= 0:
            options.insert(0, discord.SelectOption(label="Back to start", value="-1", emoji="🏠"))
        self.menu.options = options

        details, commandhelp = _command_label(self.bot, "details"), _command_label(self.bot, "commandhelp")
        self.clear_items()
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(heading),
            discord.ui.Separator(),
            discord.ui.TextDisplay("\n".join(lines)),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"-# Need more detail? Use {details} for guides or {commandhelp} for one command."),
            discord.ui.ActionRow(self.menu),
            color=PINK,
        ))

    def show_home(self):
        self._show(
            "## Veyra\nNew here? Use `!helloVeyra` to get started.",
            [f"**{emoji} {name}**\n-# {about}" for emoji, name, about, _ in HELP_MENU],
        )

    def show_category(self, index: int):
        emoji, name, about, keys = HELP_MENU[index]
        self._show(
            f"## {emoji} {name}\n{about}",
            [f"{_command_label(self.bot, key)} - {_command_data()[key]['description']}" for key in keys],
            picked=index,
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message(
                "❌ Only the person who used this command can use this menu.", ephemeral=True
            )
            return False
        return True

    async def pick_category(self, interaction: discord.Interaction):
        index = int(self.menu.values[0])
        if index < 0:
            self.show_home()
        else:
            self.show_category(index)
        await interaction.response.edit_message(view=self)


def get_command_info_embed(command_name: str):

    command_key = _normalize_command_key(command_name)
    command_data = _command_data().get(command_key)

    if not command_data:
        embed = discord.Embed(
            title="❌ Command Not Found",
            description="I don’t know that one, bruh. Check `/help` or pick a command from the suggestions.",
            color=discord.Color.red()
        )
        return embed

    embed = discord.Embed(
        title=command_data.get('title', command_name),
        description=command_data.get('description', "No description available."),
        color=discord.Color.blurple()
    )
    usage = command_data.get('usage')
    if usage:
        embed.add_field(name="Usage", value=f"`{usage}`", inline=False)
    category = command_data.get('category')
    if category:
        embed.add_field(name="Category", value=category, inline=True)
    cooldown = command_data.get('cooldown')
    if cooldown:
        embed.add_field(name="Cooldown", value=cooldown, inline=True)
    examples = command_data.get('examples')
    if examples:
        if isinstance(examples, list):
            examples_text = "\n".join(f"`{ex}`" for ex in examples)
        else:
            examples_text = f"`{examples}`"
        embed.add_field(name="Examples", value=examples_text, inline=False)
    notes = command_data.get('notes')
    if notes:
        embed.add_field(name="Notes", value=notes, inline=False)

    return embed


def _color_from_name(name: str):
    name = (name or "").lower()
    return {
        "blurple": discord.Color.blurple(),
        "green": discord.Color.green(),
        "red": discord.Color.red(),
        "gold": discord.Color.gold(),
        "purple": discord.Color.purple(),
        "orange": discord.Color.orange(),
        "blue": discord.Color.blue(),
        "pink": discord.Color.magenta(),
    }.get(name, discord.Color.blurple())



def build_page_embed(data: dict, page_index: int):
    pages = data.get("pages", [])
    page = pages[page_index]

    embed = discord.Embed(
        title=page.get("title") or data.get("title", "Help"),
        description=page.get("description", ""),
        color=_color_from_name(data.get("color", "blurple"))
    )

    # fields
    for field in page.get("fields", []):
        embed.add_field(
            name=field.get("name", "\u200b"),
            value=field.get("value", "\u200b"),
            inline=field.get("inline", False)
        )

    footer_base = data.get("footer", "")
    embed.set_footer(text=f"{footer_base} • Page {page_index+1}/{len(pages)}".strip(" • "))

    return embed


class JSONPageView(discord.ui.View):
    def __init__(self, user: discord.User, data: dict):
        super().__init__(timeout=300)
        self.user = user
        self.data = data
        self.page = 0

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message("❌ Not your embed lil bro.", ephemeral=True)
            return False
        return True

    def _update_buttons(self):
        total = len(self.data["pages"])
        self.prev_button.disabled = (self.page == 0)
        self.next_button.disabled = (self.page == total - 1)

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.gray)
    async def prev_button(self, button: discord.ui.Button, interaction: discord.Interaction):
        self.page -= 1
        self._update_buttons()
        await interaction.response.edit_message(embed=build_page_embed(self.data, self.page), view=self)

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.gray)
    async def next_button(self, button: discord.ui.Button, interaction: discord.Interaction):
        self.page += 1
        self._update_buttons()
        await interaction.response.edit_message(embed=build_page_embed(self.data, self.page), view=self)


DETAILS_MAP = {
    "battle": "battle.json",
    "quests": "quests.json",
    "jobs": "jobs.json",
    "loadout": "loadout.json",
    "race": "race.json",
    "smelting": "smelt.json",
    "inventory": "inventory.json",
    "gambling": "gambling.json",
    "alchemy": "alchemy.json",
    "potions": "potions.json",
}


def get_json_pages_embed(user: discord.User, topic: str):

    mapped_file = DETAILS_MAP.get(topic)

    if not mapped_file:
        embed = discord.Embed(
            title="❌ No such system",
            description="Try `/details jobs` or pick a topic from the menu.",
            color=discord.Color.red()
        )
        return embed, None

    SYSTEM_DETAIL = load_json(os.path.join(os.path.dirname(__file__), "helpdata", mapped_file))
    # guard
    if not SYSTEM_DETAIL.get("pages"):
        embed = discord.Embed(
            title="❌ No pages",
            description="I seem to have misplaced that guide. Try `/help` for now.",
            color=discord.Color.red()
        )
        return embed, None

    view = JSONPageView(user, SYSTEM_DETAIL)
    view._update_buttons()

    embed = build_page_embed(SYSTEM_DETAIL, 0)
    return embed, view
