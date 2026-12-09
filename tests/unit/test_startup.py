import asyncio
import builtins
import sys
from contextlib import nullcontext
from pathlib import Path
from runpy import run_path
from types import ModuleType
from unittest.mock import Mock

import dotenv
import pytest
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


@pytest.mark.parametrize(
    ("failed_cog", "enable_chat"),
    [
        pytest.param(None, False, id="all-load"),
        pytest.param("cogs.profile", False, id="required-cog-fails"),
        pytest.param(None, True, id="chat-enabled"),
    ],
)
def test_cog_loading_controls_discord_login(failed_cog, enable_chat, startup_environment, monkeypatch, caplog, capsys):
    if enable_chat:
        startup_environment["ENABLE_TALK_TO_VEYRA"] = "true"
        startup_environment["CONVO_MODEL_API_KEY"] = "offline-model-key"

    # Stand in for the catalog query made by the real startup path.
    sessionmaker = ModuleType("database.sessionmaker")
    catalog_session = Mock()
    catalog_session.query.return_value.all.return_value = []
    sessionmaker.Session = lambda: nullcontext(catalog_session)
    monkeypatch.setitem(sys.modules, "database.sessionmaker", sessionmaker)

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
