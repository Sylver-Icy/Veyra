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


def _command_name(key: str) -> str:
    return _command_data()[key]["usage"].split(" <")[0].split(" [")[0]


def _command_label(bot, key: str) -> str:
    name = _command_name(key)
    if name.startswith("/"):
        command = bot.get_application_command(name[1:])
        # makes the command tappable, groups like /work can't be
        if isinstance(command, discord.SlashCommand) and command.qualified_id:
            return command.mention
    return f"`{name}`"


class MenuView(discord.ui.DesignerView):
    """The dropdown and owner check shared by /help, /commandhelp and /details."""

    def __init__(self, user: discord.User, bot, placeholder: str):
        super().__init__(timeout=300, disable_on_timeout=True)
        self.user = user
        self.bot = bot
        self.menu = discord.ui.Select(placeholder=placeholder)
        self.menu.callback = self.picked

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message(
                "❌ Only the person who used this command can use this menu.", ephemeral=True
            )
            return False
        return True


class HelpView(MenuView):
    def __init__(self, user: discord.User, bot):
        super().__init__(user, bot, "What do you want to do?")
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

    async def picked(self, interaction: discord.Interaction):
        index = int(self.menu.values[0])
        if index < 0:
            self.show_home()
        else:
            self.show_category(index)
        await interaction.response.edit_message(view=self)


def _related_commands(key: str) -> tuple[int | None, list[str]]:
    """Find a command's /help category and the other commands to show with it."""
    group = key.split()[0]
    index = next((i for name in (key, group) for i, page in enumerate(HELP_MENU) if name in page[3]), None)
    if index is None:
        keys = ["help", "commandhelp", "details", "ping"]
    else:
        keys = HELP_MENU[index][3]
        if group in keys:
            keys = [k for k in _command_data() if k.startswith(group + " ") and k not in keys] + keys
    return index, [k for k in keys if k != key]


class CommandHelpView(MenuView):
    def __init__(self, user: discord.User, bot, key: str):
        super().__init__(user, bot, "More commands like this")
        self.show_command(key)

    def show_command(self, key: str):
        info = _command_data()[key]
        name = _command_name(key)
        self.category, related = _related_commands(key)
        self.menu.options = [
            discord.SelectOption(label=_command_name(k), value=k, description=_command_data()[k]["description"])
            for k in related
        ] + [discord.SelectOption(label="Back to /help", value="back", emoji="🏠")]

        text = []
        if info["usage"] != name:
            text.append(f"**Format**\n```\n{info['usage']}\n```")
        if examples := info.get("examples"):
            text.append(f"**{'Example' if len(examples) == 1 else 'Examples'}**\n```\n" + "\n".join(examples) + "\n```")
        if notes := info.get("notes"):
            text.append(notes)
        if cooldown := info.get("cooldown"):
            text.append(f"-# Cooldown: {cooldown}")

        items = [discord.ui.TextDisplay(f"## {name}\n{info['description']}"), discord.ui.Separator()]
        if text:
            items += [discord.ui.TextDisplay("\n".join(text)), discord.ui.Separator()]
        if self.category is not None:
            emoji, category, _, _ = HELP_MENU[self.category]
            items.append(discord.ui.TextDisplay(f"-# {emoji} {category}"))
        self.clear_items()
        self.add_item(discord.ui.Container(*items, discord.ui.ActionRow(self.menu), color=PINK))

    async def picked(self, interaction: discord.Interaction):
        key = self.menu.values[0]
        if key != "back":
            self.show_command(key)
            await interaction.response.edit_message(view=self)
            return

        view = HelpView(self.user, self.bot)
        if self.category is not None:
            view.show_category(self.category)
        self.stop()
        await interaction.response.edit_message(view=view)


def get_command_help(user: discord.User, bot, command_name: str) -> CommandHelpView | None:
    key = _normalize_command_key(command_name)
    return CommandHelpView(user, bot, key) if key in _command_data() else None


def command_not_found_embed() -> discord.Embed:
    return discord.Embed(
        title="❌ Command Not Found",
        description="I don’t know that one, bruh. Check `/help` or pick a command from the suggestions.",
        color=discord.Color.red()
    )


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


class GuideView(MenuView):
    """A /details guide with arrows and a page menu."""

    def __init__(self, user: discord.User, bot, topic: str):
        super().__init__(user, bot, "Pick a page")
        self.guide = load_json(os.path.join(os.path.dirname(__file__), "helpdata", DETAILS_MAP[topic]))
        self.back = discord.ui.Button(emoji="◀️")
        self.back.callback = self.go_back
        self.count = discord.ui.Button(disabled=True)
        self.next = discord.ui.Button(emoji="▶️")
        self.next.callback = self.go_next
        self.show_page(0)

    def show_page(self, index: int):
        pages = self.guide["pages"]
        page = pages[index]
        self.page = index
        self.menu.options = [
            discord.SelectOption(label=p["title"], value=str(i), default=i == index) for i, p in enumerate(pages)
        ]
        self.back.disabled = index == 0
        self.count.label = f"{index + 1} / {len(pages)}"
        self.next.disabled = index == len(pages) - 1

        text = "\n\n".join(f"**{field['name']}**\n{field['value']}" for field in page["fields"])
        self.clear_items()
        self.add_item(discord.ui.Container(
            discord.ui.TextDisplay(f"## {page['title']}\n{page['description']}".strip()),
            discord.ui.Separator(),
            discord.ui.TextDisplay(text),
            discord.ui.Separator(),
            discord.ui.TextDisplay(f"-# {self.guide['footer']}"),
            discord.ui.ActionRow(self.menu),
            discord.ui.ActionRow(self.back, self.count, self.next),
            color=PINK,
        ))

    async def picked(self, interaction: discord.Interaction):
        self.show_page(int(self.menu.values[0]))
        await interaction.response.edit_message(view=self)

    async def go_back(self, interaction: discord.Interaction):
        self.show_page(self.page - 1)
        await interaction.response.edit_message(view=self)

    async def go_next(self, interaction: discord.Interaction):
        self.show_page(self.page + 1)
        await interaction.response.edit_message(view=self)
