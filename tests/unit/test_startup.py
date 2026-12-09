import asyncio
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


@pytest.mark.parametrize("failed_cog", [None, "cogs.profile"], ids=["all-load", "required-cog-fails"])
def test_cog_loading_controls_discord_login(failed_cog, monkeypatch, caplog, capsys):
    # Start the real entry point without loading secrets or using a database.
    monkeypatch.setattr(dotenv, "load_dotenv", Mock())
    monkeypatch.setenv("DISCORD_TOKEN", "offline-discord-token")
    monkeypatch.setenv("DB_URL", "invalid-test-database-url")
    monkeypatch.setenv("ENABLE_TALK_TO_VEYRA", "false")
    monkeypatch.setattr(logger, "setup_logging", Mock())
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
        login.assert_called_once_with("offline-discord-token")
        assert "Loaded 14/14 required cogs" in capsys.readouterr().out

    assert len(attempted) == 14
