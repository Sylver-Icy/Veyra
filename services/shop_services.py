import logging
import random
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from datetime import date
from datetime import timedelta

from database.sessionmaker import Session
from models.inventory_model import Inventory, Items
from models.marketplace_model import ShopDaily
from models.users_model import Wallet

from utils.embeds.shopembed import get_shop_view_and_embed
from utils.time_utils import today
from utils.emotes import GOLD_EMOJI, CHIP_EMOJI
from utils.custom_errors import UserNotFoundError, VeyraError

from services.inventory_services import give_item, take_item, fetch_inventory
from services.economy_services import remove_gold, add_gold, add_chip, remove_chips

from domain.casino.rules import CONVERSION_RATES, CHIP_OFFERS
from domain.battle.gear_shards import shard_item_ids

logger = logging.getLogger(__name__)

ITEM_RATE = {
    "Common": (5, 10),
    "Rare": (15, 22),
    "Epic": (50, 70),
    "Legendary": (200, 280),
    "Paragon": (600, 900)
}

EXCLUDED_ITEMS = {
    "Hint Key": ("sell",),
    "Potion of EXP": ("sell",),
    "Jar of EXP": ("sell",),
    "Bread": ("sell",),
    "Bag of Gold": ("sell", "buyback"),
}
DAILY_SHOPS_LOCK = 848562670, 2


def _excluded_items(shop_type: str) -> list[str]:
    return [name for name, shop_types in EXCLUDED_ITEMS.items() if shop_type in shop_types]


def db_get_shop_items(shop_type: str):
    with Session() as session:
        items = (
            session.query(ShopDaily)
            .join(ShopDaily.item)
            .where(ShopDaily.shop_type == shop_type)
            .where(ShopDaily.date == today())
            .where(ShopDaily.item_id.notin_(shard_item_ids()))
            .where(Items.item_name.notin_(_excluded_items(shop_type)))
            .all()
        )

        return [
            {
                "name": s.item.item_name,
                "id": s.item_id,
                "price": s.price,
                "description": s.item.item_description,
                "type": s.item.item_type,
                "rarity": s.item.item_rarity,
                "is_bonus": s.is_bonus
            }
            for s in items
        ]

def _update_daily_shop(session, shop_date: date):
    # delete yesterday first
    session.query(ShopDaily).where(
        ShopDaily.date == (shop_date - timedelta(days=1)),
        ShopDaily.shop_type == "sell"
    ).delete()

    # skip if today's shop already exists
    existing = session.query(ShopDaily).where(
        ShopDaily.date == shop_date,
        ShopDaily.shop_type == "sell"
    ).count()
    if existing:
        return

    random_items = (
        session.query(Items)
        .where(Items.item_type == "item")
        .where(Items.item_rarity.in_(("Common", "Rare", "Epic")))
        .where(Items.item_name.notin_(_excluded_items("sell")))
        .where(Items.item_id.notin_(shard_item_ids()))
        .order_by(func.random())
        .limit(6)
        .all()
    )

    for item in random_items:
        stmt = insert(ShopDaily).values(
            shop_type="sell",
            date=shop_date,
            item_id=item.item_id,
            price=item.item_price if item.item_price is not None else calculate_buy_price(item.item_rarity, False)
        ).on_conflict_do_nothing(
            index_elements=["date", "item_id"]
        )
        session.execute(stmt)


def _update_daily_buyback_shop(session, shop_date: date):
    # delete yesterday first
    session.query(ShopDaily).where(
        ShopDaily.date == (shop_date - timedelta(days=1)),
        ShopDaily.shop_type == "buyback"
    ).delete()

    # skip if today's shop already exists
    existing = session.query(ShopDaily).where(
        ShopDaily.date == shop_date,
        ShopDaily.shop_type == "buyback"
    ).count()
    if existing:
        return

    sell_ids_subq = (
        session.query(ShopDaily.item_id)
        .where(
            ShopDaily.date == shop_date,
            ShopDaily.shop_type == "sell"
        )
    )

    random_items = (
        session.query(Items)
        .where(Items.item_type == "item")
        .where(Items.item_rarity.in_(("Common", "Rare", "Epic", "Legendary")))
        .where(Items.item_name.notin_(_excluded_items("buyback")))
        .where(Items.item_id.notin_(sell_ids_subq))
        .where(Items.item_id.notin_(shard_item_ids()))
        .order_by(func.random())
        .limit(5)
        .all()
    )

    for idx, item in enumerate(random_items):
        stmt = insert(ShopDaily).values(
            shop_type="buyback",
            date=shop_date,
            item_id=item.item_id,
            price=calculate_buy_price(item.item_rarity, bonus=(idx == 4)),
            is_bonus=(idx == 4)
        ).on_conflict_do_nothing(
            index_elements=["date", "item_id"]
        )
        session.execute(stmt)


def prepare_daily_shops():
    """Build sale stock before buyback for one UTC date, including concurrent requests."""
    with Session.begin() as session:
        session.execute(select(func.pg_advisory_xact_lock(*DAILY_SHOPS_LOCK)))
        shop_date = today()
        _update_daily_shop(session, shop_date)
        _update_daily_buyback_shop(session, shop_date)


def calculate_buy_price(rarity: str, bonus: bool) -> int:
    """
    Dynamically calculates the price at which the bot will buy items, based on rarity.

    Parameters:
    - rarity (str): The rarity level of the item.
    - bonus (bool): Whether to apply a bonus multiplier to the price.

    Returns:
    - int: The calculated price.
    """
    low, high = ITEM_RATE.get(rarity, (0, 0))

    if bonus:
        price = random.randint(low, high)
        bonus_multiplier = random.uniform(1.3, 2.2)
        return int(price * bonus_multiplier)

    else:
        return random.randint(low, high)


def daily_shop():
    """
    Returns the shop view and embed for today's shop items.

    Returns:
    - Tuple[discord.Embed, discord.ui.View]: The visual representation of the shop.
    """
    # Self-heal: ensure today's shops exist (scheduler may miss midnight)
    prepare_daily_shops()
    sell_items = db_get_shop_items("sell")
    buyback_items = db_get_shop_items("buyback")
    return get_shop_view_and_embed(sell_items, buyback_items)


def buy_item(user_id: int, item_id: int, item_quantity: int) -> str:
    """
    Handles purchasing an item from the shop.

    Parameters:
    - user_id (int): The ID of the user making the purchase.
    - item_id (int): The ID of the item to buy.
    - item_quantity (int): The quantity of the item to buy.

    Returns:
    - str: A message indicating the result of the purchase attempt.
    """
    if item_quantity <= 0:
        return "Its not funny ._."

    shop_items = db_get_shop_items("sell")

    # Check if the item exists in the current daily shop
    if item_id not in [item["id"] for item in shop_items]:
        return "That item is not currently in shop. Use `/shop` to see available items."

    # Get the price of the item
    item_price = next(item["price"] for item in shop_items if item["id"] == item_id)

    total_cost = item_price * item_quantity

    with Session() as session:
        # Lock the wallet before the item row in both shop trade paths.
        wallet = session.get(Wallet, user_id, with_for_update=True)
        if wallet is None:
            raise UserNotFoundError(user_id)

        user_gold = wallet.gold
        if user_gold < total_cost:
            if user_gold < item_price:
                return "Nuh uh! TOO BROKE BRUH. Next time check your wallet before coming here 🔪"
            return f"You can't buy that many... HOWEVER, you can get `{user_gold // item_price}` of it."

        session.get(Inventory, (user_id, item_id), with_for_update=True)
        try:
            give_item(user_id, item_id, item_quantity, session=session)
            remove_gold(user_id, total_cost, session=session)
            session.commit()
        except Exception:
            session.rollback()
            raise

    return "Purchase successful"


def sell_item(user_id: int, item_id: int, item_quantity: int) -> str:
    """
    Handles selling an item back to the buyback shop.

    Parameters:
    - user_id (int): The ID of the user selling the item.
    - item_id (int): The ID of the item to sell.
    - item_quantity (int): The quantity of the item to sell.

    Returns:
    - str: A message indicating the result of the sell attempt.
    """
    if item_quantity <= 0:
        return "You need to sell at least 1 bruh."

    buyback_items = db_get_shop_items("buyback")

    # Check if the item is wanted by the buyback shop
    if item_id not in [item["id"] for item in buyback_items]:
        return "I don't need that right now. Use `/shop` to see items I need today."

    with Session() as session:
        wallet = session.get(Wallet, user_id, with_for_update=True)
        session.get(Inventory, (user_id, item_id), with_for_update=True)

        inventory = fetch_inventory(user_id, session=session)
        item_quantity_owned = next(
            (item["item_quantity"] for item in inventory if item["item_id"] == item_id),
            0
        )

        if item_quantity_owned < item_quantity:
            if item_quantity_owned == 0:
                return "What are you tryna sell? Your soul?"
            return f"You have only {item_quantity_owned}... How were you planning to sell me {item_quantity}?"
        if wallet is None:
            raise UserNotFoundError(user_id)

        item_price = next((item["price"] for item in buyback_items if item["id"] == item_id), 0)
        total_gold = item_price * item_quantity

        try:
            take_item(user_id, item_id, item_quantity, session=session)
            add_gold(user_id, total_gold, session=session)
            session.commit()
        except Exception:
            session.rollback()
            raise

    logger.info("Items sold to Veyra", extra={
        "user": user_id,
        "flex": f"Item sold -> {item_id} at rate of -> {item_price} | Quantity -> {item_quantity}"
    })

    return (
        f"Great doing business with you! I transferred your {total_gold} {GOLD_EMOJI}.\n"
        "You can check with `/check wallet` :3"
    )

CASINO_ROTATION = {
    "date": None,
    "chip_offer_ids": [],
    "cashout_offer_ids": []
}

def get_daily_rotation():
    if CASINO_ROTATION["date"] != today():
        CASINO_ROTATION["date"] = today()

        chip_ids = list(CHIP_OFFERS.keys())
        cashout_ids = list(CONVERSION_RATES.keys())

        CASINO_ROTATION["chip_offer_ids"] = random.sample(chip_ids, min(5, len(chip_ids)))
        CASINO_ROTATION["cashout_offer_ids"] = random.sample(cashout_ids, min(5, len(cashout_ids)))

    return CASINO_ROTATION


def get_today_chip_offers():
    offer = get_daily_rotation()
    allowed_ids = offer.get("chip_offer_ids", [])

    return {k: CHIP_OFFERS[k] for k in allowed_ids if k in CHIP_OFFERS}


def get_today_cashout_offers():
    offer = get_daily_rotation()
    allowed_ids = offer.get("cashout_offer_ids", [])

    return {k: CONVERSION_RATES[k] for k in allowed_ids if k in CONVERSION_RATES}

def buy_chips(user_id: int, pack_id: str):
    allowed_ids = get_daily_rotation().get("chip_offer_ids", [])
    if pack_id not in allowed_ids:
        return "This pack is unavailable rn. Use `/casino` to check available packs."

    offer = CHIP_OFFERS.get(pack_id)
    if not offer:
        return "This pack is invalid. Ping staff."

    name = offer.get("name", "Unknown Pack")
    gold_cost = int(offer.get("gold_cost", 0) or 0)
    chips = int(offer.get("chips", 0) or 0)
    bonus = int(offer.get("bonus", 0) or 0)

    total_chips = chips + bonus

    with Session() as session:
        try:
            remove_gold(user_id, gold_cost, session)
            add_chip(user_id, total_chips, session)
            session.commit()
        except VeyraError:
            session.rollback()
            return f"Can't buy {name}! Need {gold_cost} {GOLD_EMOJI}."
        except Exception:
            session.rollback()
            raise

    return (
        f"✅ Bought **{name}**\n"
        f"Added **{total_chips}** {CHIP_EMOJI} (`{chips}` + `{bonus}` bonus)"
    )


def cashout_chips(user_id: int, pack_id: str):
    allowed_ids = get_daily_rotation().get("cashout_offer_ids", [])

    if pack_id not in allowed_ids:
        return "Nope! Use `/casino` to check available deals"

    offer = CONVERSION_RATES.get(pack_id)
    if not offer:
        return "Blehhhhhhhh" #if this line runs i'll starve till release of gta VII

    name = offer.get("name", "Unknown Pack")
    chips_cost = int(offer.get("chips_cost", 0) or 0)
    gold = int(offer.get("gold_received", 0) or 0)
    bonus = int(offer.get("bonus_gold", 0) or 0)

    total_gold = gold + bonus

    with Session() as session:
        try:
            remove_chips(user_id, chips_cost, session)
            add_gold(user_id, total_gold, session)
            session.commit()
        except VeyraError as e:
            logger.exception("Cashout failed with VeyraError: %s", e)
            session.rollback()
            return f"Can't buy {name}! Required {chips_cost}{CHIP_EMOJI}"

        except Exception:
            session.rollback()
            raise

    return (
        f"✅ Cashout Successful for **{name}**\n"
        f"Added **{total_gold}** {GOLD_EMOJI} (`{gold}` + `{bonus}` bonus)"
    )
