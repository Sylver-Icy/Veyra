from sqlalchemy import Date, cast, func, select
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from models.users_model import Friendship
from services.users_services import is_user

from domain.friendship.rules import (
    DAILY_FRIENDSHIP_CAP,
    friendship_title_and_progress,
)


# ---------------------------------------------------------------------------
# Friendship mutation services
# ---------------------------------------------------------------------------

def _current_friendship_day(session):
    return session.scalar(select(cast(func.timezone("UTC", func.clock_timestamp()), Date)))


def add_friendship(user_id: int, exp: int):
    """
    Add friendship EXP to a user, respecting daily caps.

    Args:
        user_id (int): Target user ID
        exp (int): Friendship EXP to add

    Returns:
        int | None:
            - EXP actually added
            - 0 if daily cap reached
            - None if user is not registered
    """
    if exp <= 0:
        return 0

    with Session.begin() as session:
        friendship = session.get(Friendship, user_id, with_for_update=True)
        if friendship is None:
            if not is_user(user_id, session):
                return None
            session.execute(
                insert(Friendship).values(user_id=user_id, friendship_exp=0, daily_exp=0)
                .on_conflict_do_nothing(index_elements=[Friendship.user_id])
            )
            friendship = session.get(Friendship, user_id, with_for_update=True)

        # Read the day after acquiring the row lock in case the writer waited across midnight.
        utc_day = _current_friendship_day(session)
        earned_today = (friendship.daily_exp or 0) if friendship.daily_exp_date == utc_day else 0
        awarded = min(exp, max(0, DAILY_FRIENDSHIP_CAP - earned_today))
        friendship.daily_exp_date = utc_day
        friendship.daily_exp = earned_today + awarded
        if awarded:
            friendship.friendship_exp = (friendship.friendship_exp or 0) + awarded
        return awarded


# ---------------------------------------------------------------------------
# Friendship queries
# ---------------------------------------------------------------------------

def check_friendship(user_id: int):
    """
    Fetch the friendship title and progress for a user.

    Args:
        user_id (int): Target user ID

    Returns:
        tuple[str, float]: (title, progress)
    """
    with Session() as session:
        user = session.get(Friendship, user_id)

        if user:
            exp = user.friendship_exp
            title, progress = friendship_title_and_progress(exp)
            return title, progress

        return "Stranger", 0.0
