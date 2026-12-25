SMELTER_DESCRIPTIONS = {
    0: "You haven't unlocked the Smelter yet. Unlock it with `!unlock smelter`.",
    1: "Your furnace is Level 1. You can smelt Copper using 5 Coal. The flames struggle, but they obey.",
    2: "Your furnace is Level 2. You can smelt Copper and Iron using 4 Coal per bar. The fire burns steadier.",
    3: "Your furnace is Level 3. You can smelt Copper and Iron using 4 Coal per bar. The heat is finally respectable.",
    4: "Your furnace is Level 4. You can smelt Copper and Iron using 3 Coal per bar. You’re getting good at this.",
    5: "Your furnace is Level 5. You can smelt Copper, Iron and Silver using 3 Coal per bar. Profit smells metallic.",
    6: "Your furnace is Level 6. You can smelt all metals using 2 Coal per bar. Efficiency achieved.",
    7: "Your furnace is Level 7. You can smelt all metals using only 1 Coal. Absolute furnace supremacy."
}

INVENTORY_DESCRIPTIONS = {
    0: "You haven't unlocked Inventory upgrades yet. Unlock it with `!unlock inventory`.",
    1: "Your inventory is Level 1. You have 20 slots.",
    2: "Your inventory is Level 2. You have 30 slots.",
    3: "Your inventory is Level 3. You have 40 slots.",
    4: "Your inventory is Level 4. You have 55 slots.",
    5: "Your inventory is Level 5. You have 60 slots.",
    6: "Your inventory is Level 6. You have 68 slots.",
    7: "Your inventory is Level 7. You have 70 slots."
}

POCKET_DESCRIPTIONS = {
    0: "You haven't unlocked Pocket upgrades yet. Unlock it with `!unlock pockets`.",
    1: "Your pockets are Level 1.\n"
       "Stack Limits -> Item: 10 | Potion: 1 | Mineral: 20 | Lootbox: 2 | Shard: 50",

    2: "Your pockets are Level 2.\n"
       "Stack Limits -> Item: 20 | Potion: 2 | Mineral: 30 | Lootbox: 5 | Shard: 100",

    3: "Your pockets are Level 3.\n"
       "Stack Limits -> Item: 40 | Potion: 3 | Mineral: 35 | Lootbox: 10 | Shard: 200",

    4: "Your pockets are Level 4.\n"
       "Stack Limits -> Item: 50 | Potion: 4 | Mineral: 40 | Lootbox: 12 | Shard: 300",

    5: "Your pockets are Level 5.\n"
       "Stack Limits -> Item: 100 | Potion: 5 | Mineral: 50 | Lootbox: 15 | Shard: 500"
}

BREWING_STAND_DESCRIPTIONS = {
    0: "You haven't unlocked the Brewing Stand yet. Unlock it with `!unlock brewing stand`.",
    1: "Your brewing stand is Level 1. You can brew Tier I potions.",
    2: "Your brewing stand is Level 2. You can brew Tier I and Tier II potions.",
    3: "Your brewing stand is Level 3. You can brew Tier I, Tier II, and Tier III potions."
}

BUILDING_DESCRIPTIONS = {
    "smelter": SMELTER_DESCRIPTIONS,
    "inventory": INVENTORY_DESCRIPTIONS,
    "pockets": POCKET_DESCRIPTIONS,
    "brewing stand": BREWING_STAND_DESCRIPTIONS
}


def get_building_description(building_name: str, level: int) -> str:
    building_name = building_name.lower()

    building_data = BUILDING_DESCRIPTIONS.get(building_name)
    if not building_data:
        return "Unknown building."

    description = building_data.get(level)
    if not description:
        return f"Blehhhh"

    return description
