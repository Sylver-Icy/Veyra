"""Hold, settle and recover the stakes of a direct PvP battle."""

import logging
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from database.sessionmaker import Session
from models.users_model import PvpWager, Wallet
from services.battle.settlement_services import SettlementResult, SettlementService
from services.economy_services import add_gold, remove_gold
from services.quest_services import update_quest_progress
from utils.custom_errors import UserNotFoundError


logger = logging.getLogger(__name__)
WAGER_LEASE = timedelta(minutes=5)


def _lock_wallets(session, challenger_id: int, target_id: int) -> list[int]:
    players = sorted((challenger_id, target_id))
    locked = session.scalars(
        select(Wallet.user_id).where(Wallet.user_id.in_(players)).order_by(Wallet.user_id).with_for_update()
    ).all()
    if len(locked) != len(players):
        raise UserNotFoundError(next(player_id for player_id in players if player_id not in locked))
    return players


def reserve_pvp_wager(wager_id: int, challenger_id: int, target_id: int, bet: int) -> bool:
    """Start one funded battle for these players. Insufficient funds roll back both debits."""
    if wager_id is None or bet <= 0 or challenger_id == target_id:
        raise ValueError("A wager needs an interaction ID, positive stake and two different players")

    with Session.begin() as session:
        # All contenders lock the same player wallets in ID order before checking for overlap.
        players = _lock_wallets(session, challenger_id, target_id)
        existing = session.scalar(select(PvpWager.id).where(
            PvpWager.status == "active",
            or_(PvpWager.challenger_id.in_(players), PvpWager.target_id.in_(players)),
        ).limit(1))
        if existing is not None:
            return False

        reserved = session.scalar(
            insert(PvpWager)
            .values(id=wager_id, challenger_id=challenger_id, target_id=target_id,
                    bet=bet, status="active", expires_at=func.clock_timestamp() + WAGER_LEASE)
            .on_conflict_do_nothing(index_elements=[PvpWager.id])
            .returning(PvpWager.id)
        )
        if reserved is None:
            return False

        for player_id in players:
            remove_gold(player_id, bet, session=session, track_quest=False)
        return True


def renew_pvp_wager(wager_id: int) -> bool:
    with Session.begin() as session:
        renewed = session.scalar(
            update(PvpWager)
            .where(PvpWager.id == wager_id, PvpWager.status == "active",
                   PvpWager.expires_at > func.clock_timestamp())
            .values(expires_at=func.clock_timestamp() + WAGER_LEASE)
            .returning(PvpWager.id)
        )
        return renewed is not None


def settle_pvp_wager(wager_id: int, challenger_name: str, target_name: str, p1, p2) -> SettlementResult | None:
    """Record a finished fight and pay once. A recovered or stale fight cannot settle."""
    if p1.hp > 0 and p2.hp > 0:
        raise ValueError("The battle has not finished")

    with Session.begin() as session:
        wager = session.get(PvpWager, wager_id, with_for_update=True)
        if wager is None or wager.status != "active":
            return None
        if wager.expires_at <= session.scalar(select(func.clock_timestamp())):
            return None

        players = _lock_wallets(session, wager.challenger_id, wager.target_id)
        for player_id in players:
            update_quest_progress(player_id, "GOLD_SPEND", wager.bet, session=session)
        result = SettlementService.resolve_pvp(
            challenger_id=wager.challenger_id, challenger_name=challenger_name,
            target_id=wager.target_id, target_name=target_name,
            bet=wager.bet, p1=p1, p2=p2, session=session,
        )
        wager.status = "settled"
        if not result.both_dead:
            wager.winner_id = wager.target_id if p1.hp <= 0 else wager.challenger_id
        return result


def refund_pvp_wager(wager_id: int, *, expired_only: bool = False) -> bool:
    with Session.begin() as session:
        wager = session.get(PvpWager, wager_id, with_for_update=True)
        if wager is None or wager.status != "active":
            return False
        if expired_only and wager.expires_at > session.scalar(select(func.clock_timestamp())):
            return False

        for player_id in _lock_wallets(session, wager.challenger_id, wager.target_id):
            add_gold(player_id, wager.bet, session=session, track_quest=False)
        wager.status = "refunded"
        return True


def recover_expired_pvp_wagers() -> None:
    """Refund stakes left behind by a stopped or crashed worker."""
    with Session() as session:
        pending = session.scalars(select(PvpWager.id).where(
            PvpWager.status == "active", PvpWager.expires_at <= func.clock_timestamp(),
        )).all()
    for wager_id in pending:
        try:
            if refund_pvp_wager(wager_id, expired_only=True):
                logger.info("Refunded expired PvP wager %s", wager_id)
        except Exception:
            logger.exception("Failed to refund expired PvP wager %s. Will retry.", wager_id)
