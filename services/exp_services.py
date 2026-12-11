import logging

from database.sessionmaker import Session

from models.users_model import User

from services.refferal_services import get_inviter, mark_inv_successful

from domain.progression.rules import calculate_level
from domain.refferals.rules import INVITE_QUALIFYING_LEVEL
from utils.custom_errors import UserNotFoundError

logger = logging.getLogger(__name__)

def handle_level_up(session, user, new_level: int):
    "Handles all non-Discord side effects of leveling up"
    previous_level = user.level
    user.level = new_level
    user.energy += 15
    if previous_level < INVITE_QUALIFYING_LEVEL <= new_level:
        inviter_id = get_inviter(user.user_id, session=session)
        if inviter_id is not None:
            mark_inv_successful(inviter_id, user.user_id, session=session)

    logger.info("%s has reached level %s", user.user_id, new_level)


def give_exp(session, user_id: int, exp_amount: int):
    "Synchronous EXP grant using an existing session"
    user = session.get(User, user_id, with_for_update={"key_share": True})
    if not user:
        raise UserNotFoundError(user_id)

    user.exp += exp_amount
    logger.info("%s got %s exp points.", user.user_name, exp_amount)

    current_level = user.level
    new_level = calculate_level(user.exp)

    if new_level > current_level:
        handle_level_up(session, user, new_level)

    return new_level if new_level > current_level else None

async def add_exp(user_id: int, exp_amount: int):
    "Adds exp and handles level up logic"
    try:
        with Session.begin() as session:
            new_level = give_exp(session, user_id, exp_amount)
        return new_level
    except UserNotFoundError:
        logger.warning("User ID %s not found", user_id)
    except Exception as e:
        logger.error("Error updating exp for user %s: %s", user_id, str(e))


def current_exp(user_id: int):
    "Returns current user level and experience point"
    with Session() as session:
        user = session.get(User, user_id)
        return user.exp, user.level
