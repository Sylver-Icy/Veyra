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


def get_all_commandhelp_options(query: str = "") -> list[str]:
    query = _normalize_command_key(query)
    return sorted(key for key in _command_data() if query in key)


def _command_list(prefix: str, title: str, description: str) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=discord.Color.blurple())
    sections = {}
    for entry in _command_data().values():
        # The three group overviews are searchable, but only subcommands are runnable.
        if not entry["usage"].startswith(prefix) or entry["category"].startswith("Slash Group"):
            continue
        category = entry["category"].split(" • ")[-1]
        sections.setdefault(category, []).append(f"`{entry['usage']}` — {entry['description']}")
    for category, lines in sections.items():
        embed.add_field(name=category, value="\n".join(lines), inline=False)
    embed.set_footer(text="Try /commandhelp for examples or /details for a guide. [ ] means optional.")
    return embed


def build_prefix_help_embed() -> discord.Embed:
    return _command_list(
        "!", "📘 Veyra • Prefix commands",
        "New here? Say `!helloVeyra` and reply **Yes**. Hehe, I even got you a flower 🌸\n"
        "Tap **/ Commands** below for jobs, battles and more.",
    )


def build_slash_help_embed() -> discord.Embed:
    return _command_list(
        "/", "⚔️ Veyra • Slash commands",
        "Start with `/check inventory` or try `/tutorial battle` for an optional practice fight.",
    )


class HelpView(discord.ui.View):
    def __init__(self, user: discord.User):
        super().__init__(timeout=300)  # 5 min timeout
        self.user = user
        self.current_page = "prefix"
        self.prefix_button.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user.id:
            await interaction.response.send_message(
                "❌ Only the person who used this command can use these buttons.", ephemeral=True
            )
            return False
        return True

    async def update_embed(self, interaction: discord.Interaction):
        if self.current_page == "prefix":
            embed = build_prefix_help_embed()

        else:
            embed = build_slash_help_embed()

        # Update button states
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                if child.custom_id == "prefix":
                    child.disabled = self.current_page == "prefix"
                elif child.custom_id == "slash":
                    child.disabled = self.current_page == "slash"

        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Prefix Commands", style=discord.ButtonStyle.blurple, custom_id="prefix")
    async def prefix_button(self, button: discord.ui.Button, interaction: discord.Interaction):
        self.current_page = "prefix"
        await self.update_embed(interaction)

    @discord.ui.button(label="/ Commands", style=discord.ButtonStyle.green, custom_id="slash")
    async def slash_button(self, button: discord.ui.Button, interaction: discord.Interaction):
        self.current_page = "slash"
        await self.update_embed(interaction)

    async def on_timeout(self):
        # Disable all buttons after timeout
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        try:
            await self.message.edit(view=self)
        except Exception:
            pass

def get_help_embed(user: discord.User):
    view = HelpView(user=user)
    embed = build_prefix_help_embed()
    return embed, view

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
