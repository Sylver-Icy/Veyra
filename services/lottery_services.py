import random
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from models.users_model import LotteryAnnouncement, LotteryEntries, LotteryRound
from services.economy_services import add_gold, remove_gold
from services.game_events_services import create_game_event
from services.users_services import update_biggest_lottery_win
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


def get_lottery_result(round_id: int, *, session=None) -> tuple[int, int, int, dict[int, int]] | None:
    """Draw uniformly from the closed round and calculate the prize from the same entries."""
    with (Session() if session is None else nullcontext(session)) as db_session:
        entries = db_session.execute(
            _entries_for_round(round_id).where(LotteryRound.status == "closed")
        ).all()

    tickets = [(entry.user_id, ticket) for entry in entries for ticket in (entry.tickets or [])]
    if not tickets:
        return None

    winner_id, winning_ticket = random.choice(tickets)
    ticket_counts = {entry.user_id: len(entry.tickets) for entry in entries if entry.tickets}
    return winner_id, winning_ticket, _prize_pool(entries), ticket_counts


def _record_lottery_payout(
    session, round_id: int, winner_id: int, ticket_id: int, prize: int, participants: dict[int, int],
) -> None:
    add_gold(winner_id, prize, session=session)
    update_biggest_lottery_win(winner_id, prize, session=session)
    winner_ticket_count = participants[winner_id]
    create_game_event(
        winner_id,
        "lottery_win",
        f"Won the lottery with {winner_ticket_count} ticket(s) and pocketed {prize} gold.",
        {
            "round_id": round_id,
            "ticket_id": ticket_id,
            "ticket_count": winner_ticket_count,
            "prize": prize,
        },
        session=session,
    )

    for user_id, ticket_count in participants.items():
        if user_id == winner_id:
            continue
        create_game_event(
            user_id,
            "lottery_loss",
            f"Bought {ticket_count} lottery ticket(s) and still lost the draw.",
            {
                "round_id": round_id,
                "ticket_count": ticket_count,
                "prize_pool": prize,
                "winning_ticket": ticket_id,
            },
            session=session,
        )


def settle_lottery_round(round_id: int, targets: list[dict[str, int]]) -> bool:
    """Commit the payout, saved result, and pending announcements together."""
    with Session.begin() as session:
        lottery_round = session.get(LotteryRound, round_id, with_for_update=True)
        if lottery_round is None or lottery_round.status != "closed":
            return False

        result = get_lottery_result(round_id, session=session)
        if result is None:
            winner_id, ticket_id, prize = None, None, 0
        else:
            winner_id, ticket_id, prize, participants = result
            _record_lottery_payout(session, round_id, winner_id, ticket_id, prize, participants)

        lottery_round.winner_id = winner_id
        lottery_round.winning_ticket = ticket_id
        lottery_round.prize_pool = prize
        lottery_round.settled_at = _database_now(session)
        lottery_round.status = "settled"
        session.execute(delete(LotteryEntries).where(LotteryEntries.round_id == round_id))
        session.add_all(
            LotteryAnnouncement(round_id=round_id, guild_id=target["guild_id"], channel_id=target["channel_id"])
            for target in targets
        )
        return True


def read_settled_lottery_result(round_id: int) -> tuple[int | None, int | None, int] | None:
    with Session() as session:
        result = session.execute(
            select(LotteryRound.winner_id, LotteryRound.winning_ticket, LotteryRound.prize_pool)
            .where(LotteryRound.id == round_id, LotteryRound.status == "settled")
        ).one_or_none()
        return tuple(result) if result is not None else None


def list_pending_lottery_announcements() -> list[tuple[int, int, int]]:
    with Session() as session:
        return [
            (round_id, guild_id, channel_id)
            for round_id, guild_id, channel_id in session.execute(
                select(LotteryAnnouncement.round_id, LotteryAnnouncement.guild_id, LotteryAnnouncement.channel_id)
                .join(LotteryRound)
                .where(LotteryAnnouncement.message_id.is_(None))
                .order_by(LotteryRound.cutoff, LotteryAnnouncement.guild_id)
            )
        ]


def claim_lottery_announcement(round_id: int, guild_id: int) -> datetime | None:
    """Lease a pending announcement without keeping a transaction open during Discord calls."""
    with Session.begin() as session:
        announcement = session.get(LotteryAnnouncement, (round_id, guild_id), with_for_update=True)
        if announcement is None or announcement.message_id is not None:
            return None
        now = _database_now(session)
        if announcement.lease_until is not None and announcement.lease_until > now:
            return None
        announcement.lease_until = now + timedelta(minutes=2)
        return announcement.lease_until


def _update_leased_announcement(round_id: int, guild_id: int, lease_until: datetime):
    return update(LotteryAnnouncement).where(
        LotteryAnnouncement.round_id == round_id,
        LotteryAnnouncement.guild_id == guild_id,
        LotteryAnnouncement.message_id.is_(None),
        LotteryAnnouncement.lease_until == lease_until,
    )


def mark_lottery_announcement_delivered(
    round_id: int, guild_id: int, lease_until: datetime, message_id: int,
) -> bool:
    with Session.begin() as session:
        marked = session.scalar(
            _update_leased_announcement(round_id, guild_id, lease_until)
            .values(message_id=message_id, lease_until=None)
            .returning(LotteryAnnouncement.round_id)
        )
        return marked is not None


def release_lottery_announcement(round_id: int, guild_id: int, lease_until: datetime) -> None:
    with Session.begin() as session:
        session.execute(_update_leased_announcement(round_id, guild_id, lease_until).values(lease_until=None))
