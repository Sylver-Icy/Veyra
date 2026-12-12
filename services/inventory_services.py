"""This module handles inventory-related services like adding items and assigning them to users."""
import logging
import math

import discord

from sqlalchemy import func
from typing import Tuple, Optional, List
from database.sessionmaker import Session

from models.inventory_model import Inventory, Items
from models.users_model import User, Upgrades

from domain.inventory.rules import available_inventory_slots_for_user, allowed_stack_size
from domain.battle.gear_shards import is_account_bound_shard_item
from domain.onboarding.rules import STARTER_FLOWER_ID

from services.users_services import is_user

from utils.custom_errors import UserNotFoundError, NotEnoughItemError, InvalidItemAmountError, FullInventoryError, PartialInventoryError
from utils.embeds.inventoryembed import build_inventory, build_item_info_embed


logger = logging.getLogger(__name__)


def give_item(target_id: int, item_id: int, amount: int, overflow: bool = False, session=None):
    """Gives any item to any user"""

    if amount < 1:
        raise InvalidItemAmountError

    owns_session = False
    if session is None:
        session = Session()
        owns_session = True

    try:
        user = session.get(User, target_id)
        if not user:
            raise UserNotFoundError(target_id)

        if not overflow:
            allowed = max_addable_amount(target_id, item_id, session)

            if allowed == 0:
                raise FullInventoryError()

            if allowed < amount:
                raise PartialInventoryError(requested=amount, allowed=allowed)

        entry = session.get(Inventory, (target_id, item_id))

        if entry:  # If user already have the item
            entry.item_quantity += amount
        else:
            new_entry = Inventory(
                user_id=target_id,
                item_id=item_id,
                item_quantity=amount,
            )
            session.add(new_entry)

        if overflow:
            logger.warning(
                "SYSTEM GRANT (overflow=True): user=%s item=%s amount=%s",
                target_id, item_id, amount
            )

        if owns_session:
            session.commit()

        logger.info(
            "ITEM GIVEN: user_id=%s item_id=%s amount=%s overflow=%s",
            target_id, item_id, amount, overflow
        )
    finally:
        if owns_session:
            session.close()

def take_item(target_id: int, item_id: int, amount: int, session=None):
    """
    Removes specified amount of item from target
    """

    if amount < 1:
        raise InvalidItemAmountError

    owns_session = False
    if session is None:
        session = Session()
        owns_session = True

    try:
        if not is_user(target_id, session):
            raise UserNotFoundError(target_id)

        entry = session.get(Inventory, (target_id, item_id))

        if not entry or entry.item_quantity < amount:
            raise NotEnoughItemError

        entry.item_quantity -= amount

        # delete row if it reaches 0
        if entry.item_quantity == 0:
            session.delete(entry)

        if owns_session:
            session.commit()

        logger.info(
            "ITEM TAKEN: user_id=%s item_id=%s amount=%s",
            target_id, item_id, amount
        )
    finally:
        if owns_session:
            session.close()


# Bulk removal of multiple items atomically
def take_items_bulk(target_id: int, items: dict, session):
    """
    Removes multiple items atomically from target.

    items format:
    {
        item_id: amount,
        item_id2: amount2,
        ...
    }

    Requires an external session (will NOT create or commit its own).
    """

    if session is None:
        raise ValueError("take_items_bulk requires an external session")


    # Fetch all relevant inventory rows in one query
    rows = (
    session.query(Inventory)
    .filter(
        Inventory.user_id == target_id,
        Inventory.item_id.in_(items.keys())
    )
    .with_for_update()
    .all()
)

    inventory_map = {row.item_id: row for row in rows}

    # Validation pass
    for item_id, amount in items.items():
        if amount < 1:
            raise InvalidItemAmountError

        entry = inventory_map.get(item_id)

        if not entry or entry.item_quantity < amount:
            raise NotEnoughItemError

    # Mutation pass (only runs if validation succeeded)
    for item_id, amount in items.items():
        entry = inventory_map[item_id]
        entry.item_quantity -= amount

        if entry.item_quantity == 0:
            session.delete(entry)



def transfer_item(sender_id: int, receiver_id: int, item_id: int, amount: int):
    """
    Atomically transfers item from sender → receiver
    """

    if amount < 1:
        raise InvalidItemAmountError

    with Session() as session:

        if not is_user(sender_id, session):
            raise UserNotFoundError(sender_id)

        if not is_user(receiver_id, session):
            raise UserNotFoundError(receiver_id)

        if is_account_bound_shard_item(item_id):
            return "account_bound"

        try:
            #Lock sender inventory row
            entry1 = (
                session.query(Inventory)
                .filter_by(user_id=sender_id, item_id=item_id)
                .with_for_update()
                .one_or_none()
            )

            if not entry1 or entry1.item_quantity < amount:
                raise NotEnoughItemError

            # Lock receiver inventory row (if exists)
            entry2 = (
                session.query(Inventory)
                .filter_by(user_id=receiver_id, item_id=item_id)
                .with_for_update()
                .one_or_none()
            )

            #Capacity check
            if not allow_item_in_inventory(receiver_id, item_id, amount, session):
                return "full_inventory"

            # 🔧 Mutations
            entry1.item_quantity -= amount

            if entry1.item_quantity == 0:
                session.delete(entry1)

            if entry2:
                entry2.item_quantity += amount
            else:
                session.add(Inventory(
                    user_id=receiver_id,
                    item_id=item_id,
                    item_quantity=amount
                ))

            #atomic
            session.commit()
            logger.info(
    "ITEM TRANSFERRED: %s → %s | item=%s amount=%s",
    sender_id, receiver_id, item_id, amount
)

        except:
            session.rollback()
            raise

def fetch_inventory(user_id: int, session=None, category: Optional[str] = None) -> List[dict]:
    """Returns a list of items in user's inventory (excluding zero quantity).
    If session is provided, it will be reused. Otherwise, a new session is created.
    If category is provided, it can match either item type or rarity.
    """

    owns_session = False

    if session is None:
        session = Session()
        owns_session = True

    try:
        query = (
            session.query(Inventory, Items)
            .join(Items, Inventory.item_id == Items.item_id)
            .filter(
                Inventory.user_id == user_id,
                Inventory.item_quantity > 0
            )
        )

        if category:
            normalized = category.strip().lower()
            query = query.filter(
                (Items.item_type == normalized) |
                (func.lower(Items.item_rarity) == normalized)
            )

        inventory = query.order_by(Items.item_name.asc()).all()

        result = []
        for entry, item in inventory:
            result.append({
                "item_id": entry.item_id,
                "item_name": item.item_name,
                "item_quantity": entry.item_quantity,
                "item_type": item.item_type,
                "item_rarity": item.item_rarity,
                "item_description": item.item_description,
                "item_icon": item.item_icon
            })

        return result

    finally:
        if owns_session:
            session.close()

def get_inventory(user_id: int, user_name: str, cataegory: str) -> Tuple[Optional[str], Optional[discord.Embed]]:
    with Session() as session:
        user = session.get(User, user_id)
        result = fetch_inventory(user_id, session=session, category=cataegory)

        if not result and not user.starter_given:
            # Older profiles may still be eligible for the original inventory gift.
            user = session.get(User, user_id, with_for_update=True, populate_existing=True)
            if not user.starter_given:
                give_item(user_id, STARTER_FLOWER_ID, 1, session=session)
                user.starter_given = True
                session.commit()
                return ("start_event", None)
            result = fetch_inventory(user_id, session=session, category=cataegory)
        return (None, build_inventory(user_name, result))

def get_item_details(user_id, item_id: int):
    item_details = {}
    with Session() as session:
        item = session.get(Items, item_id)
        user_inv = session.get(Inventory, (user_id, item_id))
        if not item:
            return None
        item_details['name'] = item.item_name
        item_details['description'] = item.item_description
        item_details['type'] = item.item_type
        item_details['rarity'] = item.item_rarity
        item_details['icon'] = item.item_icon
        item_details['amount_owned'] = user_inv.item_quantity if user_inv else 0
    return build_item_info_embed(item_details)

def use_item(user_id: int, item_id: int) -> tuple[str, int | None]:
    """Return the item-use message and any committed new level."""
    from utils.usable_items import UsableItemHandler

    with Session() as session:
        try:
            item = session.get(Items, item_id)
            if not item:
                return "That item doesn't exist.", None

            if not item.item_usable:
                return f"{item.item_name} can’t be used.", None

            registration = UsableItemHandler.get_handler(item.item_name)
            if registration is None:
                return f"{item.item_name} is marked as usable but has no handler (dev issue).", None

            handler, uses_session = registration
            if uses_session:
                # Lock the player before the inventory row, as listing creation does.
                if session.get(User, user_id, with_for_update={"key_share": True}) is None:
                    raise UserNotFoundError(user_id)
                take_items_bulk(user_id, {item.item_id: 1}, session)
                message, new_level = handler(user_id, session=session)
            else:
                take_item(user_id, item.item_id, 1, session=session)
                message, new_level = handler(user_id), None

            session.commit()

            return message, new_level

        except NotEnoughItemError:
            session.rollback()
            return f"You don't have any {item.item_name} left....", None

        except Exception:
            session.rollback()
            raise


def calculate_slots_used(user_id: int, session) -> int:
    """
    Returns how many inventory slots the user is currently using.
    Each item consumes ceil(quantity / stack_limit) slots.
    """
    # get user upgrades once
    user_pockets = session.get(Upgrades, (user_id, "pockets"))

    # fetch inventory joined with items for type
    rows = (
        session.query(Inventory.item_id, Inventory.item_quantity, Items.item_type)
        .join(Items, Inventory.item_id == Items.item_id)
        .filter(Inventory.user_id == user_id)
        .all()
    )

    total_slots_used = 0

    for _, qty, item_type in rows:
        if qty <= 0:
            continue

        stack_limit = allowed_stack_size(user_pockets.level, item_type)

        stacks_needed = math.ceil(qty / stack_limit)

        total_slots_used += stacks_needed

    return total_slots_used


def max_addable_amount(user_id: int, item_id: int, session) -> int:
    """
    Returns the maximum amount of item_id that can be added right now,
    given inventory slot + stacking constraints.
    """
    user_inv = session.get(Upgrades, (user_id, "inventory"))
    user_pockets = session.get(Upgrades, (user_id, "pockets"))

    item = session.get(Items, item_id)
    if not item:
        return 0

    stack_limit = allowed_stack_size(user_pockets.level, item.item_type)
    slots_allowed = available_inventory_slots_for_user(user_inv.level)

    slots_used_now = calculate_slots_used(user_id, session)
    free_slots = max(0, slots_allowed - slots_used_now)

    entry = session.get(Inventory, (user_id, item_id))
    current_qty = entry.item_quantity if entry else 0

    # If user doesn't already have the item, they need at least 1 slot to add any
    if current_qty == 0:
        return free_slots * stack_limit

    # User already has this item -> can fill current partial stack without new slots
    remainder = current_qty % stack_limit
    room_in_current_stack = (stack_limit - remainder) if remainder != 0 else 0

    return room_in_current_stack + (free_slots * stack_limit)


def allow_item_in_inventory(user_id: int, item_id: int, amount: int, session) -> bool:
    return max_addable_amount(user_id, item_id, session) >= amount
