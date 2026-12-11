import random
from datetime import timedelta, timezone

from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from models.users_model import LotteryEntries, LotteryRound
from services.economy_services import remove_gold
from utils.custom_errors import NotEnoughGoldError, UserNotFoundError, UserNotRegisteredError


class LotteryRoundClosedError(Exception):
    """The advertised round is no longer accepting tickets."""


def _database_now(session):
    return session.scalar(select(func.clock_timestamp())).astimezone(timezone.utc)


def get_or_open_lottery_round() -> tuple[int, int]:
    """Return the ID and price of the shared lottery for the current UTC day."""
    with Session.begin() as session:
        now = _database_now(session)
        cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        ticket_price = 50 if now.weekday() >= 5 else 10
        session.execute(
            insert(LotteryRound)
            .values(cutoff=cutoff, ticket_price=ticket_price)
            .on_conflict_do_nothing(index_elements=[LotteryRound.cutoff])
        )
        round_id, stored_price = session.execute(
            select(LotteryRound.id, LotteryRound.ticket_price).where(LotteryRound.cutoff == cutoff)
        ).one()
        return round_id, stored_price


def create_ticket(user_id: int, round_id: int) -> int:
    """Buy one ticket in the advertised round, or return zero for insufficient gold."""
    with Session.begin() as session:
        lottery_round = session.get(LotteryRound, round_id, with_for_update=True)
        if (
            lottery_round is None
            or lottery_round.status != "open"
            or _database_now(session) >= lottery_round.cutoff
        ):
            raise LotteryRoundClosedError(round_id)

        try:
            remove_gold(user_id, lottery_round.ticket_price, session=session)
        except NotEnoughGoldError:
            return 0
        except UserNotFoundError as exc:
            raise UserNotRegisteredError(user_id) from exc

        # The round lock serializes numbering across purchases and across bot processes.
        ticket_id = random.randint(1_000_000, 9_999_999)
        while session.scalar(select(exists().where(
            LotteryEntries.round_id == round_id,
            LotteryEntries.tickets.contains([ticket_id]),
        ))):
            ticket_id = random.randint(1_000_000, 9_999_999)

        entry = session.get(LotteryEntries, (round_id, user_id))
        if entry is None:
            session.add(LotteryEntries(round_id=round_id, user_id=user_id, tickets=[ticket_id]))
        else:
            entry.tickets = (entry.tickets or []) + [ticket_id]

        return ticket_id


def close_due_lottery_round() -> int | None:
    """Stop sales in the oldest due round before settlement reads its tickets."""
    with Session.begin() as session:
        lottery_round = session.scalar(
            select(LotteryRound)
            .where(
                LotteryRound.cutoff <= _database_now(session),
                LotteryRound.status.in_(("open", "closed")),
            )
            .order_by(LotteryRound.cutoff)
            .limit(1)
            .with_for_update()
        )
        if lottery_round is None:
            return None
        lottery_round.status = "closed"
        return lottery_round.id


def _entries_for_round(round_id: int):
    # Migrated entries retain the recorded prices used by the old draw.
    return (
        select(
            LotteryEntries.user_id,
            LotteryEntries.tickets,
            func.coalesce(LotteryEntries.legacy_ticket_price, LotteryRound.ticket_price).label("ticket_price"),
        )
        .join(LotteryRound)
        .where(LotteryEntries.round_id == round_id)
    )


def _prize_pool(entries):
    return sum(len(entry.tickets or []) * entry.ticket_price for entry in entries)


def get_lottery_stats(round_id: int) -> tuple[int, int]:
    """Return the ticket count and prize pool for the advertised round."""
    with Session() as session:
        entries = session.execute(_entries_for_round(round_id)).all()
        return sum(len(entry.tickets or []) for entry in entries), _prize_pool(entries)


def get_user_tickets(user_id: int, round_id: int) -> list[int]:
    with Session() as session:
        entry = session.get(LotteryEntries, (round_id, user_id))
        return (entry.tickets or []) if entry else []


def get_lottery_result(round_id: int) -> tuple[int, int, int, dict[int, int]] | None:
    """Draw uniformly from the closed round and calculate the prize from the same entries."""
    with Session() as session:
        entries = session.execute(
            _entries_for_round(round_id).where(LotteryRound.status == "closed")
        ).all()

    tickets = [(entry.user_id, ticket) for entry in entries for ticket in (entry.tickets or [])]
    if not tickets:
        return None

    winner_id, winning_ticket = random.choice(tickets)
    ticket_counts = {entry.user_id: len(entry.tickets) for entry in entries if entry.tickets}
    return winner_id, winning_ticket, _prize_pool(entries), ticket_counts


def clear_lottery_round(round_id: int) -> None:
    """Clear only the tickets for the closed round whose result was published."""
    with Session.begin() as session:
        lottery_round = session.get(LotteryRound, round_id, with_for_update=True)
        if lottery_round is None or lottery_round.status != "closed":
            return
        session.execute(delete(LotteryEntries).where(LotteryEntries.round_id == round_id))
        lottery_round.status = "cleared"
