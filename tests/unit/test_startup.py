import asyncio
import builtins
import sys
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from runpy import run_path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import dotenv
import discord
import pytest
from apscheduler.events import EVENT_JOB_EXECUTED
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from discord.ext import commands

from utils import logger


ENTRY_POINT = Path(__file__).resolve().parents[2] / "veyra.py"


@pytest.fixture
def startup_environment(monkeypatch):
    values = {
        "DISCORD_TOKEN": "offline.discord.token",
        "DB_URL": "postgresql+psycopg2:///offline?host=/nonexistent-veyra-test-socket",
        "ENABLE_TALK_TO_VEYRA": "false",
    }
    for name in (*values, "CONVO_MODEL_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def load_test_environment(path):
        assert path == "veyra.env"
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    monkeypatch.setattr(dotenv, "load_dotenv", load_test_environment)
    monkeypatch.setattr(logger, "setup_logging", Mock())
    return values


@pytest.fixture
def startup_database_stub(monkeypatch):
    # Stand in for the catalog query made by the real startup path.
    sessionmaker = ModuleType("database.sessionmaker")
    catalog_session = Mock()
    catalog_session.query.return_value.all.return_value = []
    sessionmaker.Session = lambda: nullcontext(catalog_session)
    sessionmaker.engine = object()
    monkeypatch.setitem(sys.modules, "database.sessionmaker", sessionmaker)

    from database import migrate, seed

    startup = Mock()
    monkeypatch.setattr(migrate, "upgrade_database", startup.migrate)
    monkeypatch.setattr(seed, "seed_core_data", startup.seed)
    return startup, sessionmaker.engine


@pytest.mark.parametrize(
    ("failed_cog", "enable_chat"),
    [
        pytest.param(None, False, id="all-load"),
        pytest.param("cogs.profile", False, id="required-cog-fails"),
        pytest.param(None, True, id="chat-enabled"),
    ],
)
def test_cog_loading_controls_discord_login(
    failed_cog, enable_chat, startup_environment, startup_database_stub, monkeypatch, caplog, capsys
):
    if enable_chat:
        startup_environment["ENABLE_TALK_TO_VEYRA"] = "true"
        startup_environment["CONVO_MODEL_API_KEY"] = "offline-model-key"

    load_extension = commands.Bot.load_extension
    failure = RuntimeError("Injected cog loading failure")
    attempted = []

    def load_cog(bot, name):
        attempted.append(name)
        if name == failed_cog:
            raise failure
        return load_extension(bot, name)

    login = Mock()
    monkeypatch.setattr(commands.Bot, "load_extension", load_cog)
    monkeypatch.setattr(commands.Bot, "run", login)

    async def start():
        return run_path(str(ENTRY_POINT), run_name="__main__")

    if failed_cog:
        with pytest.raises(SystemExit) as exit_info:
            asyncio.run(start())
        assert exit_info.value.code == 1
        login.assert_not_called()
        assert "Loaded 13/14 required cogs" in capsys.readouterr().out
        assert any(
            "profile" in record.getMessage()
            and record.exc_info
            and record.exc_info[1] is failure
            for record in caplog.records
        )
    else:
        namespace = asyncio.run(start())
        assert len(namespace["bot"].extensions) == 14
        login.assert_called_once_with(startup_environment["DISCORD_TOKEN"])
        assert namespace["ENABLE_TALK_TO_VEYRA"] is enable_chat
        if enable_chat:
            assert namespace["brain"].api_key == startup_environment["CONVO_MODEL_API_KEY"]
        assert "Loaded 14/14 required cogs" in capsys.readouterr().out

    assert len(attempted) == 14
    startup, engine = startup_database_stub
    assert startup.mock_calls == [call.migrate(engine), call.seed(engine)]


def test_help_matches_the_registered_commands_and_topics(
    startup_environment, startup_database_stub, monkeypatch,
):
    from utils.embeds.help import helpembed as help_ui

    monkeypatch.setattr(commands.Bot, "run", Mock())

    async def run():
        bot = run_path(str(ENTRY_POINT), run_name="__main__")["bot"]
        player = SimpleNamespace(id=1)
        view = help_ui.HelpView(player, bot)
        interaction = SimpleNamespace(user=player, response=SimpleNamespace(edit_message=AsyncMock()))

        def menu_text(view):
            text = "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))
            assert len(text) <= 4000
            assert len(list(view.walk_children())) <= 40
            assert 0 < len(view.menu.options) <= 25
            assert all(len(option.label) <= 100 and len(option.description or "") <= 100 for option in view.menu.options)
            return text

        async def pick(value, view=view):
            view.menu.refresh_state(Mock(spec=discord.Interaction, data={"values": [str(value)]}))
            await view.picked(interaction)

        home = menu_text(view)
        pages = []
        for index, (_, name, _, _) in enumerate(help_ui.HELP_MENU):
            assert name in home
            await pick(index)
            assert interaction.response.edit_message.await_args.kwargs == {"view": view}
            pages.append(menu_text(view))
        await pick(-1)
        assert menu_text(view) == home
        menu = "\n".join(pages)

        registered = {"!" + cmd.name for cmd in bot.commands}
        slash_commands = {cmd.name: cmd for cmd in bot.pending_application_commands}
        groups = set()
        for name, cmd in slash_commands.items():
            if isinstance(cmd, discord.SlashCommandGroup):
                groups.add(name)
                registered.update(f"/{name} {sub.name}" for sub in cmd.subcommands)
            else:
                registered.add("/" + name)
        assert set(help_ui.get_all_commandhelp_options()) == groups | {
            name[1:].lower() for name in registered
        }
        for name in registered:
            card = help_ui.get_command_help(player, bot, name)
            text = menu_text(card)
            assert text.startswith(f"## {name}\n")
            usage = help_ui.get_usage(name)
            assert usage.split(" <")[0].split(" [")[0] == name
            assert usage in text
            await pick(card.menu.options[0].value, card)
            assert interaction.response.edit_message.await_args.kwargs == {"view": card}
            await pick("back", card)
            assert isinstance(interaction.response.edit_message.await_args.kwargs["view"], help_ui.HelpView)
            group = name.split()[0] if name[1:].split()[0] in groups else name
            assert name in ("!ping", "/help") or f"`{name}`" in menu or f"`{group}`" in menu, name

        # every ! command can show its format when something is missing
        for command in bot.commands:
            ctx = SimpleNamespace(send=AsyncMock(), author=SimpleNamespace(name="player"), command=command)
            error = commands.MissingRequiredArgument(SimpleNamespace(name="item"))
            await bot.get_cog("ErrorHandler").on_command_error(ctx, error)
            assert f"`!{command.name}" in ctx.send.await_args.args[0]

        assert help_ui.get_command_help(player, bot, "nope") is None

        autocomplete = slash_commands["commandhelp"].options[0].autocomplete
        assert "work thief" in autocomplete(SimpleNamespace(value="/work thief"))
        assert "check wallet" in autocomplete(SimpleNamespace(value="wallet"))
        assert len(autocomplete(SimpleNamespace(value=""))) <= 25
        assert "helloveyra" in autocomplete(SimpleNamespace(value="!hello"))
        topics = {choice.value.lower() for choice in slash_commands["details"].options[0].choices}
        assert topics == set(help_ui.DETAILS_MAP)
        assert "loan" not in topics
        for topic in topics:
            guide = help_ui.GuideView(player, bot, topic)
            titles = [page["title"] for page in guide.guide["pages"]]
            assert guide.back.disabled
            for title in titles[1:]:
                await guide.next.callback(interaction)
                assert menu_text(guide).startswith(f"## {title}\n")
            assert guide.next.disabled
            await guide.back.callback(interaction)
            assert menu_text(guide).startswith(f"## {titles[-2]}\n")
            await pick(0, guide)
            assert menu_text(guide).startswith(f"## {titles[0]}\n")
            assert interaction.response.edit_message.await_args.kwargs == {"view": guide}

    asyncio.run(run())


def test_new_players_get_registration_prompt_and_registered_players_can_play(
    startup_environment, startup_database_stub, monkeypatch,
):
    from domain.guild.guild_config import VEYRA_GUILD_ID

    monkeypatch.setattr(commands.Bot, "run", Mock())

    async def run():
        namespace = run_path(str(ENTRY_POINT), run_name="__main__")
        bot = namespace["bot"]
        monkeypatch.setitem(namespace["is_registered"].__globals__, "is_user", lambda user_id: user_id == 2)
        for context_type in (commands.Context, discord.ApplicationContext):
            ctx = Mock(spec=context_type)
            ctx.command = SimpleNamespace(name="battle")
            ctx.guild = SimpleNamespace(id=VEYRA_GUILD_ID)
            ctx.channel = SimpleNamespace(id=10)
            ctx.author = SimpleNamespace(id=1)
            ctx.respond = AsyncMock()
            ctx.send = AsyncMock()
            assert not await bot.can_run(ctx)
            if context_type is discord.ApplicationContext:
                assert "!helloVeyra" in ctx.respond.await_args.args[0]
                assert ctx.respond.await_args.kwargs == {"ephemeral": True}
                ctx.send.assert_not_awaited()
            else:
                assert "!helloVeyra" in ctx.send.await_args.args[0]
                assert not ctx.send.await_args.kwargs
                ctx.respond.assert_not_awaited()

            ctx.author.id = 2
            assert await bot.can_run(ctx)

        tutorial = next(command for command in bot.pending_application_commands if command.name == "tutorial")
        [option] = tutorial.options
        assert option.name == "tutorial_type"
        assert [(choice.name, choice.value) for choice in option.choices] == [("Battle", "battle")]
        start_lesson = AsyncMock()
        tutorial_globals = tutorial.callback.__globals__
        monkeypatch.setitem(tutorial_globals["TUTORIAL_STARTERS"], tutorial_globals["TutorialType"].BATTLE, start_lesson)
        await tutorial.callback(bot.get_cog("Profile"), ctx, tutorial_type="battle")
        start_lesson.assert_awaited_once_with(ctx, ctx.author)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param("DISCORD_TOKEN", None, id="missing-token"),
        pytest.param("DISCORD_TOKEN", "   ", id="blank-token"),
        pytest.param("DISCORD_TOKEN", "do-not-log-token-value", id="malformed-token"),
        pytest.param("DB_URL", None, id="missing-db-url"),
        pytest.param("DB_URL", "   ", id="blank-db-url"),
        pytest.param("DB_URL", "not-a-url", id="malformed-db-url"),
        pytest.param("DB_URL", "sqlite:///offline.db", id="unsupported-database"),
        pytest.param("DB_URL", "postgresql+asyncpg:///offline", id="async-driver"),
        pytest.param("DB_URL", "postgresql+unknown:///offline", id="unknown-driver"),
        pytest.param("DB_URL", "postgresql://tester:do-not-log-password@localhost:bad/offline", id="malformed-port"),
        pytest.param("DB_URL", "postgresql://localhost:70000/offline", id="port-out-of-range"),
        pytest.param("CONVO_MODEL_API_KEY", None, id="missing-enabled-chat-key"),
        pytest.param("CONVO_MODEL_API_KEY", "   ", id="blank-enabled-chat-key"),
    ],
)
def test_invalid_configuration_stops_startup(setting, value, startup_environment, monkeypatch, caplog):
    if value is None:
        startup_environment.pop(setting, None)
    else:
        startup_environment[setting] = value
    if setting == "CONVO_MODEL_API_KEY":
        startup_environment["ENABLE_TALK_TO_VEYRA"] = "true"

    real_import = builtins.__import__

    def reject_database_imports(name, *args, **kwargs):
        if name.partition(".")[0] in {"database", "models", "services"}:
            pytest.fail(f"Startup attempted to import {name} before rejecting invalid configuration")
        return real_import(name, *args, **kwargs)

    login = Mock()
    monkeypatch.setattr(builtins, "__import__", reject_database_imports)
    monkeypatch.setattr(commands.Bot, "run", login)

    with pytest.raises(SystemExit) as exit_info:
        run_path(str(ENTRY_POINT), run_name="__main__")

    assert exit_info.value.code == 1
    login.assert_not_called()
    assert setting in caplog.text
    assert "do-not-log-token-value" not in caplog.text
    assert "do-not-log-password" not in caplog.text


@pytest.mark.parametrize(
    ("failed_step", "log_message"),
    [
        pytest.param(None, None, id="repeated-ready"),
        pytest.param("sync", "Failed to synchronize slash commands", id="slash-sync-failure"),
        pytest.param("invites", "Failed to cache guild invites", id="invite-cache-failure"),
        pytest.param("lottery", "Failed to post initial lottery announcement", id="lottery-post-failure"),
        pytest.param("shops", "Daily shop preparation failed", id="shop-preparation-failure"),
    ],
)
def test_on_ready_starts_scheduler_once(
    failed_step, log_message, startup_environment, startup_database_stub, monkeypatch, caplog
):
    from utils import jobs
    from utils.embeds.lottery import sendlottery

    failure = RuntimeError("Injected startup failure")
    scheduler = AsyncIOScheduler()
    setup = Mock()
    original_start = scheduler.start
    setup.start.side_effect = lambda: original_start(paused=True)
    monkeypatch.setattr(scheduler, "start", setup.start)
    monkeypatch.setattr(jobs, "scheduler", scheduler)
    monkeypatch.setattr(jobs, "prepare_daily_shops", setup.shop)
    if failed_step == "shops":
        setup.shop.side_effect = [failure, None]

    async def post_lottery(bot):
        assert scheduler.running
        await asyncio.sleep(0)
        if failed_step == "lottery":
            raise failure

    lottery = AsyncMock(side_effect=post_lottery)
    monkeypatch.setattr(sendlottery, "send_lottery", lottery)
    monkeypatch.setattr(commands.Bot, "run", Mock())

    async def reconnect():
        entry = run_path(str(ENTRY_POINT), run_name="__main__")
        ready = entry["on_ready"]
        bot = entry["bot"]
        async def sync_commands():
            assert scheduler.running
            await asyncio.sleep(0)
            if failed_step == "sync":
                raise failure

        sync = AsyncMock(side_effect=sync_commands)
        invite_cache = AsyncMock(side_effect=failure if failed_step == "invites" else None)
        monkeypatch.setattr(bot, "sync_commands", sync)
        monkeypatch.setitem(ready.__globals__, "create_inv_cache", invite_cache)

        try:
            # Exercise both overlapping ready events and a later reconnect.
            await asyncio.gather(ready(), ready())
            await ready()

            assert scheduler.running
            job_ids = [job.id for job in scheduler.get_jobs()]
            assert len(job_ids) == len(set(job_ids)) == 11
            assert "retry_lottery_results" in job_ids
            assert "reset_all_daily_exp" not in job_ids
            assert setup.mock_calls == [call.start()]
            assert sync.await_count == invite_cache.await_count == 3
            lottery.assert_awaited_once_with(bot)

            shop_job = scheduler.get_job(jobs.DAILY_SHOPS_JOB_ID)
            assert shop_job.next_run_time <= datetime.now(timezone.utc)
            referral_job = scheduler.get_job("process_referrals")
            assert referral_job.func is jobs.process_referrals
            assert referral_job.next_run_time <= datetime.now(timezone.utc)
            assert referral_job.trigger.interval == timedelta(minutes=1)
            wager_recovery = scheduler.get_job("recover_expired_pvp_wagers")
            assert wager_recovery.func is jobs.recover_expired_pvp_wagers
            assert wager_recovery.next_run_time <= datetime.now(timezone.utc)
            weekly_job = scheduler.get_job("send_weekly_leaderboard")
            assert weekly_job.func is jobs.send_weekly_leaderboard
            assert weekly_job.next_run_time <= datetime.now(timezone.utc)
            sunday = datetime(2040, 1, 8, tzinfo=timezone.utc)
            assert weekly_job.trigger.get_next_fire_time(None, sunday) == sunday
            assert weekly_job.trigger.get_next_fire_time(sunday, sunday) == sunday + timedelta(minutes=1)
            if failed_step == "shops":
                # Run the real worker and prevent other scheduled jobs from running.
                for job_id in job_ids:
                    if job_id != shop_job.id:
                        scheduler.remove_job(job_id)
                completed_runs = asyncio.Queue()
                scheduler.add_listener(completed_runs.put_nowait, EVENT_JOB_EXECUTED)

                before_failure = datetime.now(timezone.utc)
                scheduler.resume()
                await asyncio.wait_for(completed_runs.get(), timeout=5)
                setup.shop.assert_called_once_with()
                retry_at = scheduler.get_job(shop_job.id).next_run_time
                assert before_failure + timedelta(minutes=1) <= retry_at
                assert retry_at <= datetime.now(timezone.utc) + timedelta(minutes=1)

                # Advance the retry without waiting a minute.
                retry_now = datetime.now(timezone.utc)
                scheduler.modify_job(shop_job.id, next_run_time=retry_now)
                await asyncio.wait_for(completed_runs.get(), timeout=5)
                assert setup.shop.call_count == 2
                tomorrow = retry_now.date() + timedelta(days=1)
                assert scheduler.get_job(shop_job.id).next_run_time == datetime(
                    tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=timezone.utc
                )
                assert scheduler.running
        finally:
            if scheduler.running:
                scheduler.shutdown()
                await asyncio.sleep(0)

    asyncio.run(reconnect())
    error_records = [record for record in caplog.records if record.exc_info]
    if failed_step:
        assert len(error_records) == (1 if failed_step in {"lottery", "shops"} else 3)
        assert all(
            log_message in record.getMessage() and record.exc_info[1] is failure
            for record in error_records
        )
    else:
        assert not error_records


@pytest.mark.parametrize("reason", ["Pre-migration backup failed.", "Alembic migration failed."])
def test_database_startup_failure_blocks_seed_cogs_and_login(
    reason, startup_environment, startup_database_stub, monkeypatch, caplog
):
    from database.migrate import MigrationError

    startup, engine = startup_database_stub
    startup.migrate.side_effect = MigrationError(reason)
    load_cog = Mock()
    login = Mock()
    monkeypatch.setattr(commands.Bot, "load_extension", load_cog)
    monkeypatch.setattr(commands.Bot, "run", login)

    with pytest.raises(SystemExit) as exit_info:
        run_path(str(ENTRY_POINT), run_name="__main__")

    assert exit_info.value.code == 1
    assert startup.mock_calls == [call.migrate(engine)]
    load_cog.assert_not_called()
    login.assert_not_called()
    assert reason in caplog.text
