import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from services import tutorial_services
from services.battle.battle_view import TutorialBattleRoundView
from services.battle import tutorial_battle_services


class FakeResponse:
    def __init__(self):
        self.messages = []

    async def send_message(self, content, **kwargs):
        self.messages.append((content, kwargs))


class FakeInteraction:
    def __init__(self, user_id):
        self.user = type("User", (), {"id": user_id})()
        self.response = FakeResponse()


class FakeCtx:
    def __init__(self):
        self.author = SimpleNamespace(id=123, name="Newbie", mention="<@123>")
        self.round_messages = []
        self.respond = AsyncMock()
        self.channel = SimpleNamespace(send=AsyncMock(side_effect=self.send))

    async def send(self, content=None, **kwargs):
        message = SimpleNamespace(edit=AsyncMock())
        if "view" in kwargs:
            self.round_messages.append(message)
        return message


def test_tutorial_wrong_move_sends_ephemeral_error_without_locking():
    async def run_click():
        view = TutorialBattleRoundView(
            player_id=1,
            veyra_id=99,
            required_move="attack",
            veyra_move="recover",
            required_label="Attack",
            timeout=120,
        )
        interaction = FakeInteraction(1)
        await view._handle_player_move(interaction, "block")
        return view, interaction

    view, interaction = asyncio.run(run_click())

    assert interaction.response.messages == [
        ("Not yet. You're learning rn; experiment later. Press **Attack**.", {"ephemeral": True})
    ]
    assert view.moves == {}


def test_tutorial_correct_move_locks_both_moves_and_disables_buttons():
    async def run_click():
        view = TutorialBattleRoundView(
            player_id=1,
            veyra_id=99,
            required_move="attack",
            veyra_move="recover",
            required_label="Attack",
            timeout=120,
        )
        interaction = FakeInteraction(1)
        await view._handle_player_move(interaction, "attack")
        return view, interaction

    view, interaction = asyncio.run(run_click())

    assert interaction.response.messages == [
        ("Locked **Attack** ✅", {"ephemeral": True})
    ]
    assert view.moves == {1: "attack", 99: "recover"}
    assert all(child.disabled for child in view.children)


def test_tutorial_script_is_five_moves_and_ends_with_user_win():
    session = tutorial_battle_services._build_tutorial_session("Newbie")

    outcomes = [
        tutorial_battle_services._resolve_tutorial_step(session, step)
        for step in tutorial_battle_services.TUTORIAL_STEPS
    ]

    assert len(outcomes) == 5
    assert [step.required_move for step in tutorial_battle_services.TUTORIAL_STEPS] == [
        "attack",
        "block",
        "counter",
        "recover",
        "cast",
    ]
    assert session.p1.hp > 0
    assert session.p2.hp <= 0


def test_tutorial_final_embed_points_to_main_next_steps():
    embed = tutorial_battle_services.build_tutorial_final_embed()

    values = "\n".join(field.value for field in embed.fields)

    assert embed.title == "Welcome to Natlade"
    assert "/battle" in values
    assert "/work knight" in values
    assert "/casino" in values
    assert "/gamble slots" in values
    assert "/help" in values
    assert "/details battle" in values


def test_tutorial_timeout_message_mentions_user_and_tells_them_to_restart():
    player = type("Player", (), {"id": 123, "mention": "<@123>"})()

    assert tutorial_battle_services.build_tutorial_timeout_message(player) == (
        "<@123> ig you r too scared to continue fight. "
        "Try `/tutorial battle` when u have courage."
    )


def test_only_learner_activity_resets_tutorial_inactivity():
    async def run():
        view = TutorialBattleRoundView(1, 99, "attack", "recover", "Attack", timeout=120)
        timer = Mock()
        view._inactivity_timer = timer
        bystander = FakeInteraction(2)

        await view._handle_player_move(bystander, "attack")
        timer.reschedule.assert_not_called()
        assert bystander.response.messages == [("Not your lesson.", {"ephemeral": True})]

        await view._handle_player_move(FakeInteraction(1), "block")
        timer.reschedule.assert_called_once()
        assert view.moves == {}

    asyncio.run(run())


def test_tutorial_completes_and_can_be_replayed(monkeypatch):
    complete = Mock(side_effect=[True, False])
    monkeypatch.setattr(tutorial_battle_services, "complete_tutorial", complete)

    async def run():
        original = FakeCtx()
        replay = FakeCtx()
        for ctx in (original, replay):
            async def send(content=None, **kwargs):
                if view := kwargs.get("view"):
                    assert view.inactivity_seconds == 120
                    assert "2 minutes" in kwargs["embed"].description
                    await view._handle_player_move(FakeInteraction(ctx.author.id), view.required_move)
                return await ctx.send(content, **kwargs)

            ctx.channel.send.side_effect = send
            await tutorial_battle_services.start_tutorial_battle(ctx, ctx.author, round_pause=0)
            assert ctx.respond.await_args.kwargs["ephemeral"] is True
            assert len(ctx.round_messages) == 5
            for message in ctx.round_messages:
                message.edit.assert_awaited_once_with(view=None)
            assert ctx.channel.send.await_args.args == (tutorial_battle_services.TUTORIAL_FINAL_MESSAGE,)
            assert ctx.author.id not in tutorial_services.ACTIVE_TUTORIALS

    asyncio.run(run())
    assert complete.call_args_list == [call(123, tutorial_services.TutorialType.BATTLE)] * 2


def test_inactive_tutorial_clears_controls_and_releases_player(monkeypatch):
    ctx = FakeCtx()
    complete = Mock()
    monkeypatch.setattr(tutorial_battle_services, "TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(tutorial_battle_services, "complete_tutorial", complete)

    async def run():
        for _ in range(2):
            await tutorial_battle_services.start_tutorial_battle(ctx, ctx.author, round_pause=0)
            assert ctx.author.id not in tutorial_services.ACTIVE_TUTORIALS

    asyncio.run(run())
    assert len(ctx.round_messages) == 2
    for message in ctx.round_messages:
        message.edit.assert_awaited_once_with(view=None)
    assert ctx.channel.send.await_args.args == (tutorial_battle_services.build_tutorial_timeout_message(ctx.author),)
    complete.assert_not_called()


def test_tutorial_rejects_overlap_and_cleans_up_on_cancellation():
    async def run():
        opened = asyncio.Event()
        first = FakeCtx()
        second = FakeCtx()

        async def send(content=None, **kwargs):
            message = await first.send(content, **kwargs)
            if "view" in kwargs:
                opened.set()
            return message

        first.channel.send.side_effect = send
        running = asyncio.create_task(tutorial_battle_services.start_tutorial_battle(first, first.author))
        try:
            await asyncio.wait_for(opened.wait(), timeout=5)
            await tutorial_battle_services.start_tutorial_battle(second, second.author)
            second.respond.assert_awaited_once_with(tutorial_battle_services.TUTORIAL_BUSY_MESSAGE, ephemeral=True)
            second.channel.send.assert_not_awaited()
            assert first.author.id in tutorial_services.ACTIVE_TUTORIALS
        finally:
            running.cancel()
            with pytest.raises(asyncio.CancelledError):
                await running

        first.round_messages[0].edit.assert_awaited_once_with(view=None)
        assert first.author.id not in tutorial_services.ACTIVE_TUTORIALS

    asyncio.run(run())
