import asyncio
import builtins
import sys
from contextlib import nullcontext
from pathlib import Path
from runpy import run_path
from types import ModuleType
from unittest.mock import AsyncMock, Mock, call

import dotenv
import pytest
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
    monkeypatch.setattr(jobs, "update_daily_shop", setup.shop)
    monkeypatch.setattr(jobs, "update_daily_buyback_shop", setup.buyback)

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
            assert setup.mock_calls == [call.shop(), call.buyback(), call.start()]
            assert sync.await_count == invite_cache.await_count == 3
            lottery.assert_awaited_once_with(bot)
        finally:
            if scheduler.running:
                scheduler.shutdown()
                await asyncio.sleep(0)

    asyncio.run(reconnect())
    error_records = [record for record in caplog.records if record.exc_info]
    if failed_step:
        assert len(error_records) == (1 if failed_step == "lottery" else 3)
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
