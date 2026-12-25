import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from services.battle import settlement_services
from services.battle.battle_class import Battle
from services.battle.battlemanager_class import BattleManager
from services.battle.spell_class import Fireball
from services.battle.weapon_class import TrainingBlade
from utils.embeds import battleembed


@pytest.mark.parametrize("bet, expected", [(0, 0), (1, 1), (11, 19), (100, 180)])
def test_challenge_and_victory_show_the_settled_payout(monkeypatch, bet, expected):
    challenger = SimpleNamespace(id=1, name="Kai", hp=10)
    target = SimpleNamespace(id=2, name="Luna", hp=0)
    ctx = SimpleNamespace(
        bot=SimpleNamespace(fetch_user=AsyncMock(side_effect=[challenger, target])),
        respond=AsyncMock(),
    )
    monkeypatch.setattr(battleembed.BattleRequestView, "wait", AsyncMock())
    asyncio.run(battleembed.send_battle_challenge(ctx, challenger.id, target.id, bet))
    challenge = ctx.respond.call_args.kwargs["embed"].description
    match = battleembed.build_match_found_embed(challenger.id, bet, 123).description

    credit = Mock()
    monkeypatch.setattr(settlement_services, "_add_gold", credit)
    for helper in ("_inc_battles_won", "_update_quest_progress", "_decrease_quest_progress"):
        monkeypatch.setattr(settlement_services, helper, Mock())
    session = object()
    result = settlement_services.SettlementService.resolve_pvp(
        challenger_id=challenger.id, challenger_name=challenger.name,
        target_id=target.id, target_name=target.name, bet=bet,
        p1=challenger, p2=target, session=session,
    )
    victory = battleembed.build_final_embed(result.winner_name, result.loser_name, bet).description
    if bet:
        credit.assert_called_once_with(challenger.id, expected, session=session)
        for description in (match, challenge, victory):
            assert f"Winner payout after fees** • {expected} gold" in description
    else:
        credit.assert_not_called()
        assert "Free match" in match and "Free match" in challenge
        assert "gold" not in victory


def test_double_ko_mentions_lost_stakes_only_in_paid_duels():
    free = battleembed.build_final_embed(None, None, 0, both_dead=True)
    paid = battleembed.build_final_embed(None, None, 11, both_dead=True)
    assert "stakes" not in free.description
    assert "Both stakes" in paid.description
    assert "Winner payout" not in paid.description


def test_counter_stalemate_reports_each_fighters_actual_penalty():
    a = Battle("Kai", Fireball(), TrainingBlade())
    b = Battle("Luna", Fireball(), TrainingBlade())
    b.defense = 9
    manager = BattleManager(a, b)
    manager.execute_turn("counter", "counter")
    result = manager.resolve_round_result()
    assert (a.defense, a.hp, b.defense, b.hp) == (0, 40, 9, 35)
    assert "Kai lost 10 Defense" in result.text
    assert "Luna lost 5 HP" in result.text


def test_fireball_text_matches_damage():
    caster = Battle("Kai", Fireball(), TrainingBlade())
    target = Battle("Luna", Fireball(), TrainingBlade())
    caster.mana = 15
    before = target.hp
    success, message = caster.cast(target)
    assert success and f"{before - target.hp} damage" in message
