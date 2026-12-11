from datetime import date, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from models.users_model import WeeklyLeaderboardResult
from services.economy_services import get_richest_users
from services.users_services import inc_top_leaderboard
from utils.time_utils import today


def record_weekly_leaderboard() -> bool:
    """Save one set of standings and award first place for the current UTC week."""
    day = today()
    week_start = day - timedelta(days=(day.weekday() + 1) % 7)

    with Session.begin() as session:
        if session.get(WeeklyLeaderboardResult, week_start) is not None:
            return False

        standings = [
            {"user_id": wallet.user_id, "gold": wallet.gold}
            for wallet in get_richest_users(3, session=session)
        ]
        inserted = session.scalar(
            insert(WeeklyLeaderboardResult)
            .values(week_start=week_start, standings=standings)
            .on_conflict_do_nothing(index_elements=[WeeklyLeaderboardResult.week_start])
            .returning(WeeklyLeaderboardResult.week_start)
        )
        if inserted is None:
            return False
        if standings:
            inc_top_leaderboard(standings[0]["user_id"], session=session)
        return True


def list_pending_leaderboard_weeks() -> list[date]:
    with Session() as session:
        return session.scalars(
            select(WeeklyLeaderboardResult.week_start)
            .where(
                WeeklyLeaderboardResult.standings.is_not(None),
                WeeklyLeaderboardResult.message_id.is_(None),
            )
            .order_by(WeeklyLeaderboardResult.week_start)
        ).all()


def claim_weekly_leaderboard_announcement(week_start: date):
    """Lease the saved result for delivery without holding a transaction open."""
    now = func.now()
    with Session.begin() as session:
        claim = session.execute(
            update(WeeklyLeaderboardResult)
            .where(
                WeeklyLeaderboardResult.week_start == week_start,
                WeeklyLeaderboardResult.standings.is_not(None),
                WeeklyLeaderboardResult.message_id.is_(None),
                or_(
                    WeeklyLeaderboardResult.lease_until.is_(None),
                    WeeklyLeaderboardResult.lease_until <= now,
                ),
            )
            .values(lease_until=now + timedelta(minutes=2))
            .returning(WeeklyLeaderboardResult.standings, WeeklyLeaderboardResult.lease_until)
        ).one_or_none()
        if claim is not None:
            return claim.standings, claim.lease_until
        return None


def finish_weekly_leaderboard_announcement(
    week_start: date, lease_until: datetime, message_id: int | None,
) -> None:
    with Session.begin() as session:
        session.execute(
            update(WeeklyLeaderboardResult)
            .where(
                WeeklyLeaderboardResult.week_start == week_start,
                WeeklyLeaderboardResult.lease_until == lease_until,
                WeeklyLeaderboardResult.message_id.is_(None),
            )
            .values(message_id=message_id, lease_until=None)
        )
