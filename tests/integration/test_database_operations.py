"""Opt-in tests that own and clean up their PostgreSQL cluster."""

import asyncio
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic, sleep
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import discord
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from discord import Bot
from psycopg2 import connect, sql
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from database import backup, migrate


ROOT = Path(__file__).resolve().parents[2]
APP_REVISION = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
TEST_UPGRADE_REVISION = "test_upgrade"
CLUSTER_ROLE = "veyra_test_admin"
TEST_ROLE = "veyra_test"
TEST_PASSWORD = "synthetic password @ : % \\"


@pytest.fixture(scope="module")
def cluster_url():
    pg_bin = os.getenv("VEYRA_TEST_PG_BIN")
    if not pg_bin:
        pytest.skip("Set VEYRA_TEST_PG_BIN to test against disposable PostgreSQL.")
    pg_bin = Path(pg_bin).resolve()
    with pytest.MonkeyPatch.context() as isolated_env, TemporaryDirectory(prefix="veyra-pg-", dir="/tmp") as scratch:
        for key in os.environ.copy():
            if key.startswith(("PG", "RCLONE_")):
                isolated_env.delenv(key)

        root = Path(scratch).resolve()
        data = root / "data"
        password_file = root / "password"
        password_file.write_text(TEST_PASSWORD + "\n")
        password_file.chmod(0o600)
        port = "55438"
        env = {"PATH": f"{pg_bin}{os.pathsep}{os.defpath}", "LC_ALL": "C"}
        subprocess.run(
            [
                pg_bin / "initdb", "-D", data, "-A", "scram-sha-256", "-U", CLUSTER_ROLE,
                "--pwfile", password_file, "--no-locale", "-E", "UTF8",
            ],
            cwd=root, env=env, check=True, stdout=subprocess.DEVNULL,
        )
        password_file.unlink()
        pg_ctl = [pg_bin / "pg_ctl", "-w", "-D", data]
        try:
            subprocess.run(
                [*pg_ctl, "-l", root / "postgres.log", "-o",
                 f"-F -p {port} -c listen_addresses= -c unix_socket_directories={root}", "start"],
                cwd=root, env=env, check=True, stdout=subprocess.DEVNULL,
            )
            with closing(connect(host=str(root), port=port, dbname="postgres", user=CLUSTER_ROLE,
                                 password=TEST_PASSWORD)) as connection, connection.cursor() as cursor:
                connection.autocommit = True
                cursor.execute("SELECT inet_server_addr() IS NULL, current_setting('listen_addresses')")
                assert cursor.fetchone() == (True, "")
                cursor.execute(
                    sql.SQL("CREATE ROLE {} LOGIN CREATEDB PASSWORD %s").format(sql.Identifier(TEST_ROLE)),
                    (TEST_PASSWORD,),
                )
            yield URL.create(
                "postgresql+psycopg2", username=TEST_ROLE, password=TEST_PASSWORD,
                database="postgres", query={"host": str(root), "port": port},
            )
        finally:
            if (data / "postmaster.pid").exists():
                subprocess.run(
                    [*pg_ctl, "-m", "fast", "stop"],
                    cwd=root, env=env, check=True, stdout=subprocess.DEVNULL,
                )


@pytest.fixture
def database(cluster_url, tmp_path, monkeypatch):
    pg_bin = Path(os.environ["VEYRA_TEST_PG_BIN"]).resolve()
    original_path = os.environ.get("PATH", os.defpath)
    monkeypatch.setenv("PATH", f"{pg_bin}{os.pathsep}{original_path}")
    directory = tmp_path / "backups"
    monkeypatch.setenv("VEYRA_BACKUP_DIR", str(directory))

    name = "veyra_case_" + uuid4().hex[:12]
    with closing(connect(**backup._connection_options(cluster_url))) as connection:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
    engine = create_engine(cluster_url.set(database=name))
    try:
        yield engine, directory
    finally:
        engine.dispose()


def isolate_service_imports(monkeypatch):
    # Isolate service imports from the configured database and its item catalog.
    database_module = ModuleType("database.sessionmaker")
    catalog = Mock()
    catalog.query.return_value.all.return_value = []
    database_module.Session = lambda: nullcontext(catalog)
    database_module.engine = object()
    monkeypatch.setitem(sys.modules, "database.sessionmaker", database_module)


def values(engine, statement):
    with engine.connect() as connection:
        return connection.execute(text(statement)).scalars().all()


def deploy_pending_revision(tmp_path, monkeypatch, *, fails=False):
    revisions = tmp_path / "migrations"
    shutil.copytree(ROOT / "migrations", revisions, ignore=shutil.ignore_patterns("__pycache__"))
    filename = revisions / "versions" / f"{TEST_UPGRADE_REVISION}.py"
    filename.write_text(
        "from alembic import op\n"
        f"revision = {TEST_UPGRADE_REVISION!r}\n"
        f"down_revision = {APP_REVISION!r}\n"
        "def upgrade():\n"
        "    op.execute('ALTER TABLE synthetic_progress ADD COLUMN upgraded boolean DEFAULT true')\n"
        + ("    op.execute('SELECT 1 / 0')\n" if fails else "")
    )
    config = tmp_path / "alembic.ini"
    config.write_text("[alembic]\nscript_location = %(here)s/migrations\npath_separator = os\n")
    monkeypatch.setattr(migrate, "ALEMBIC_CONFIG", config)


def add_synthetic_progress(engine):
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE synthetic_progress (score integer NOT NULL)"))
        connection.execute(text("INSERT INTO synthetic_progress VALUES (317)"))


def test_fresh_and_repeated_bot_startup(database):
    engine, directory = database
    boot = """
import asyncio
import runpy
from unittest.mock import patch
from discord.ext import commands

async def start():
    with patch("dotenv.load_dotenv"), patch("utils.logger.setup_logging"), patch.object(commands.Bot, "run") as login:
        runpy.run_path("veyra.py", run_name="__main__")
        login.assert_called_once_with("offline.discord.token")
    from services.users_services import add_user, is_user
    if not is_user(91001):
        assert add_user(91001, "Synthetic Player")

asyncio.run(start())
"""
    for attempt in range(2):
        result = subprocess.run(
            [sys.executable, "-B", "-c", boot], cwd=ROOT, text=True, capture_output=True, timeout=25,
            env={
                "PATH": os.environ["PATH"],
                "DB_URL": engine.url.render_as_string(hide_password=False),
                "DISCORD_TOKEN": "offline.discord.token",
                "VEYRA_BACKUP_DIR": str(directory),
                "ENABLE_TALK_TO_VEYRA": "false",
            },
        )
        assert result.returncode == 0, result.stderr
        assert "Loaded 14/14 required cogs" in result.stdout
        assert values(engine, "SELECT version_num FROM alembic_version") == [APP_REVISION]
        assert values(engine, "SELECT count(*) FROM items") == [55]
        assert values(engine, "SELECT count(*) FROM upgrade_definitions") == [22]
        assert values(engine, "SELECT user_name FROM users WHERE user_id = 91001") == ["Synthetic Player"]
        assert values(engine, "SELECT item_price FROM items WHERE item_id = 183") == [0]
        if attempt == 0:
            with engine.begin() as connection:
                connection.execute(text("UPDATE items SET item_price = 999 WHERE item_id = 183"))
    assert not directory.exists()


def test_existing_upgrade_backs_up_once_and_restores_old_revision(database, monkeypatch, tmp_path):
    engine, directory = database
    migrate.upgrade_database(engine)
    add_synthetic_progress(engine)
    deploy_pending_revision(tmp_path, monkeypatch)

    with ThreadPoolExecutor(max_workers=2) as workers:
        starts = [workers.submit(migrate.upgrade_database, engine) for _ in range(2)]
        for start in starts:
            start.result(timeout=35)

    archive, = directory.glob("veyra-pre-migration-*.dump")
    assert archive.stat().st_mode & 0o077 == 0
    assert values(engine, "SELECT version_num FROM alembic_version") == [TEST_UPGRADE_REVISION]
    assert values(engine, "SELECT upgraded FROM synthetic_progress") == [True]
    migrate.upgrade_database(engine)
    assert list(directory.glob("*.dump")) == [archive]

    target = backup.restore_backup(engine.url, archive)
    assert target.startswith("veyra_restore_") and target != engine.url.database
    restored = create_engine(engine.url.set(database=target))
    try:
        assert values(restored, "SELECT version_num FROM alembic_version") == [APP_REVISION]
        assert values(restored, "SELECT score FROM synthetic_progress") == [317]
        assert values(restored, """
            SELECT column_name FROM information_schema.columns WHERE table_name = 'synthetic_progress'
        """) == ["score"]
    finally:
        restored.dispose()

    with pytest.raises(backup.BackupError, match="already exists"):
        backup.restore_backup(engine.url, archive, target=target)
    with pytest.raises(backup.BackupError, match="new, separate database"):
        backup.restore_backup(engine.url, archive, target=engine.url.database)


@pytest.mark.parametrize("broken_stage", ["pg_dump", "Archive verification"])
def test_backup_failure_keeps_old_revision(database, monkeypatch, tmp_path, broken_stage):
    engine, directory = database
    migrate.upgrade_database(engine)
    add_synthetic_progress(engine)
    deploy_pending_revision(tmp_path, monkeypatch)

    original_run = backup._run

    def failed_command(stage, program, *args, **kwargs):
        if stage == broken_stage:
            return original_run(stage, program, "--veyra-test-invalid-option", **kwargs)
        return original_run(stage, program, *args, **kwargs)

    monkeypatch.setattr(backup, "_run", failed_command)
    with pytest.raises(migrate.MigrationError, match="verified pre-migration backup"):
        migrate.upgrade_database(engine)
    assert not list(directory.iterdir())
    assert values(engine, "SELECT version_num FROM alembic_version") == [APP_REVISION]
    assert values(engine, "SELECT score FROM synthetic_progress") == [317]


def test_failed_migration_rolls_back_and_keeps_verified_archive(database, monkeypatch, tmp_path):
    engine, directory = database
    migrate.upgrade_database(engine)
    add_synthetic_progress(engine)
    deploy_pending_revision(tmp_path, monkeypatch, fails=True)

    with pytest.raises(migrate.MigrationError, match="apply pending Alembic migrations"):
        migrate.upgrade_database(engine)

    archive, = directory.glob("veyra-pre-migration-*.dump")
    backup._verify_archive(archive)
    assert values(engine, "SELECT version_num FROM alembic_version") == [APP_REVISION]
    assert values(engine, """
        SELECT column_name FROM information_schema.columns WHERE table_name = 'synthetic_progress'
    """) == ["score"]


def test_unversioned_database_with_objects_is_backed_up(database):
    engine, directory = database
    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA existing_schema"))

    migrate.upgrade_database(engine)

    assert len(list(directory.glob("veyra-pre-migration-*.dump"))) == 1
    assert values(engine, "SELECT version_num FROM alembic_version") == [APP_REVISION]


def test_tutorial_migration_preserves_completed_battle_tutorials(database, monkeypatch):
    from models.users_model import TutorialCompletion, User
    from services import tutorial_services

    engine, _ = database
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0007")

    sessions = sessionmaker(bind=engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add_all([
            User(user_id=91001, user_name="Finished", joined=now, exp=100),
            User(user_id=91002, user_name="In progress", joined=now, exp=200),
            User(user_id=91003, user_name="Newcomer", joined=now),
        ])
        session.flush()
        session.execute(text("UPDATE users SET tutorial_state = :state WHERE user_id = :user_id"), [
            {"user_id": 91001, "state": -1},
            {"user_id": 91002, "state": 1},
            {"user_id": 91003, "state": 0},
        ])

    migrate.upgrade_database(engine)
    migrate.upgrade_database(engine)

    with sessions.begin() as session:
        completions = session.scalars(select(TutorialCompletion)).all()
        assert [(row.user_id, row.tutorial_type, row.completed_at) for row in completions] == [(91001, "battle", None)]
        session.add(TutorialCompletion(user_id=91001, tutorial_type="economy"))
    assert values(engine, "SELECT exp FROM users ORDER BY user_id") == [100, 200, 0]
    assert values(engine, "SELECT tutorial_type FROM tutorial_completions ORDER BY tutorial_type") == ["battle", "economy"]
    with pytest.raises(IntegrityError), sessions.begin() as session:
        session.add(TutorialCompletion(user_id=91001, tutorial_type="battle"))

    monkeypatch.setattr(tutorial_services, "_completion_store", lambda: (sessions, TutorialCompletion))
    battle = tutorial_services.TutorialType.BATTLE
    assert tutorial_services.tutorial_completed(91001, battle)
    assert not tutorial_services.complete_tutorial(91001, battle)
    assert not tutorial_services.tutorial_completed(91002, battle)
    assert run_contending_operations(
        engine, sessions,
        lambda: tutorial_services.complete_tutorial(91003, battle),
        lambda: tutorial_services.complete_tutorial(91003, battle),
        locked_table="tutorial_completions",
    ) == (True, False)
    assert tutorial_services.tutorial_completed(91003, battle)

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.check(config)
        command.downgrade(config, "0007")
    assert values(engine, "SELECT tutorial_state FROM users ORDER BY user_id") == [-1, 0, -1]


def test_queue_migration_accepts_zero_stakes_and_preserves_existing_entries(database):
    from models.users_model import BattleQueue, User

    engine, _ = database
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")

    sessions = sessionmaker(bind=engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add_all([
            User(user_id=91001, user_name="Wagered Player", joined=now),
            User(user_id=91002, user_name="Free Player", joined=now),
            BattleQueue(user_id=91001, min_bet=10, max_bet=100),
        ])
    with pytest.raises(IntegrityError, match="battle_queue_min_bet_check"), sessions.begin() as session:
        session.add(BattleQueue(user_id=91002, min_bet=0, max_bet=0))

    migrate.upgrade_database(engine)

    with sessions.begin() as session:
        session.add(BattleQueue(user_id=91002, min_bet=0, max_bet=0))
    with sessions() as session:
        ranges = session.execute(
            select(BattleQueue.min_bet, BattleQueue.max_bet).order_by(BattleQueue.user_id)
        ).all()
        assert ranges == [(10, 100), (0, 0)]

    for min_bet, max_bet in [(0, 100), (-10, 0)]:
        with pytest.raises(IntegrityError, match="battle_queue_min_bet_check"), sessions.begin() as session:
            entry = session.get(BattleQueue, 91002)
            entry.min_bet = min_bet
            entry.max_bet = max_bet


@pytest.mark.parametrize(
    ("bet", "winner_index", "starting_gold"),
    [
        pytest.param(0, 0, 0, id="free-challenger-wins"),
        pytest.param(0, 1, 250, id="free-target-wins"),
        pytest.param(100, 0, 500, id="wagered-challenger-wins"),
        pytest.param(100, 1, 500, id="wagered-target-wins"),
    ],
)
def test_pvp_wallets_wins_and_quests(database, monkeypatch, bet, winner_index, starting_gold):
    from domain.quests.rules import get_quest_by_id
    from models.users_model import BattleQueue, User, UserQuest, UserStats, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)

    isolate_service_imports(monkeypatch)

    from cogs.battle import Battle
    from services import economy_services, quest_services, users_services
    from services.battle import battle_queue, battle_simulation, loadout_services, wager_services

    for module in (economy_services, quest_services, users_services, battle_queue, loadout_services, wager_services):
        monkeypatch.setattr(module, "Session", sessions)

    challenger, target = (
        SimpleNamespace(id=user_id, name=name, mention=f"<@{user_id}>", send=AsyncMock())
        for user_id, name in [(91001, "Challenger"), (91002, "Target")]
    )
    players = (challenger, target)
    winner, loser = players[winner_index], players[1 - winner_index]
    winner_quest = "battle_warrior" if winner_index == 0 else "battle_streak"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        for player in players:
            quest_id = winner_quest if player is winner else "battle_streak"
            progress = 0 if player is winner else 2
            session.add_all([
                User(user_id=player.id, user_name=player.name, joined=now),
                Wallet(user_id=player.id, gold=starting_gold),
                UserStats(user_id=player.id),
                UserQuest(
                    user_id=player.id, quest_id=quest_id, progress=progress,
                    target=get_quest_by_id(quest_id)["target"], expires_at=now + timedelta(days=1),
                ),
            ])

    def balances():
        with sessions() as session:
            return [session.get(Wallet, player.id).gold for player in players]

    async def finish_battle(*, session, finalizer, after_round, **kwargs):
        assert balances() == [starting_gold - bet, starting_gold - bet]
        losing_fighter = session.p2 if winner_index == 0 else session.p1
        losing_fighter.hp = 0
        result = session.get_result_state()
        if after_round is not None:
            assert await after_round(result)
        await finalizer(result)

    runner = AsyncMock(side_effect=finish_battle)
    monkeypatch.setattr(battle_simulation, "_run_battle_session", runner)

    async def respond(*args, view=None, **kwargs):
        if view is not None:
            assert balances() == [starting_gold, starting_gold]
            accept = next(child for child in view.children if child.label == "Accept")
            interaction = SimpleNamespace(user=target, response=SimpleNamespace(
                edit_message=AsyncMock(), send_message=AsyncMock(),
            ))
            await accept.callback(interaction)
            await accept.callback(interaction)
            interaction.response.edit_message.assert_awaited_once()
            assert view.accepted is True

    bot = SimpleNamespace(
        user=SimpleNamespace(id=99999),
        fetch_user=AsyncMock(side_effect={player.id: player for player in players}.__getitem__),
    )
    cog = Battle(bot)
    ctx = SimpleNamespace(
        author=challenger, bot=bot, channel=SimpleNamespace(id=1, send=AsyncMock()),
        respond=AsyncMock(side_effect=respond), send=AsyncMock(),
        response=SimpleNamespace(is_done=lambda: False),
        interaction=SimpleNamespace(id=113),
    )

    async def play():
        registry = Bot()
        registry.add_cog(cog)
        if bet == 0:
            assert not cog.open_to_battle.options
            waiting = SimpleNamespace(author=target, response=ctx.response, respond=AsyncMock())
            await cog.open_to_battle.callback(cog, waiting)
            with sessions() as session:
                entry = session.get(BattleQueue, target.id)
                assert (entry.min_bet, entry.max_bet) == (0, 0)
            await cog.open_to_battle.callback(cog, ctx)
            with sessions() as session:
                assert session.get(BattleQueue, target.id) is None
        else:
            assert {option.name for option in cog.battle.options} == {"target", "bet"}
            await cog.battle.callback(cog, ctx, target, bet)

    asyncio.run(play())

    runner.assert_awaited_once()
    ctx.channel.send.assert_awaited_once()
    expected_gold = [starting_gold - bet, starting_gold - bet]
    if bet:
        expected_gold[winner_index] += 180
    assert balances() == expected_gold
    with sessions() as session:
        assert session.get(UserStats, winner.id).battles_won == 1
        assert session.get(UserStats, loser.id).battles_won == 0
        winner_progress = session.scalar(select(UserQuest.progress).where(UserQuest.user_id == winner.id))
        loser_progress = session.scalar(select(UserQuest.progress).where(UserQuest.user_id == loser.id))
        assert winner_progress == 1
        assert loser_progress == 0


@pytest.fixture
def pvp_wagers(database, monkeypatch):
    from models.users_model import PvpWager, User, UserQuest, UserStats, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import economy_services, quest_services, users_services
    from services.battle import battle_simulation, loadout_services, wager_services

    for module in (economy_services, quest_services, users_services, loadout_services, wager_services):
        monkeypatch.setattr(module, "Session", sessions)
    monkeypatch.setattr(battle_simulation, "ACTIVE_BATTLES", {})
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    players = (91001, 91002, 91003)
    with sessions.begin() as session:
        for player_id in players:
            session.add(User(user_id=player_id, user_name=f"Player {player_id}", joined=now, wallet=Wallet(gold=500)))
            session.add(UserStats(user_id=player_id))
            session.add(UserQuest(
                user_id=player_id, quest_id="big_spender", progress=0, target=1000,
                expires_at=now + timedelta(days=1),
            ))

    def wager_rows():
        with sessions() as session:
            return session.execute(select(PvpWager.id, PvpWager.status, PvpWager.winner_id)
                                   .order_by(PvpWager.id)).all()

    return SimpleNamespace(
        engine=engine, sessions=sessions, players=players, service=wager_services,
        simulation=battle_simulation, wager_rows=wager_rows,
        balances=lambda: values(engine, "SELECT gold FROM wallet ORDER BY user_id"),
        wins=lambda: values(engine, "SELECT battles_won FROM user_stats ORDER BY user_id"),
        quest_progress=lambda: values(engine, "SELECT progress FROM quests ORDER BY user_id"),
        reserve=lambda: wager_services.reserve_pvp_wager(115, players[0], players[1], 100),
        settle=lambda: wager_services.settle_pvp_wager(
            115, "Challenger", "Target", SimpleNamespace(hp=5), SimpleNamespace(hp=0),
        ),
        refund=lambda: wager_services.refund_pvp_wager(115),
    )


@pytest.mark.parametrize(
    "scenario", ["busy", "challenge-failed", "second-stake-missing", "start-failed", "cancelled", "result-failed"],
)
def test_direct_pvp_preserves_wagers_when_battle_or_discord_fails(pvp_wagers, monkeypatch, scenario):
    from cogs import battle
    from models.users_model import Wallet

    pvp = pvp_wagers
    challenger, target = (SimpleNamespace(id=player_id, name=name, mention=f"<@{player_id}>")
                          for player_id, name in zip(pvp.players, ("Challenger", "Target")))
    discord_failure = discord.HTTPException(SimpleNamespace(status=503, reason="Unavailable"), "Injected failure")
    bot = SimpleNamespace(
        user=SimpleNamespace(id=99999),
        fetch_user=AsyncMock(side_effect={player.id: player for player in (challenger, target)}.__getitem__),
    )
    monkeypatch.setattr(battle, "tutorial_completed", Mock(return_value=True))

    async def respond(*args, view=None, **kwargs):
        if view is None:
            return
        assert pvp.balances() == [500, 500, 500]
        if scenario == "challenge-failed":
            raise discord_failure
        action = next(child for child in view.children if child.label == "Accept")
        await action.callback(SimpleNamespace(user=target, response=SimpleNamespace(edit_message=AsyncMock())))
        if scenario == "second-stake-missing":
            with pvp.sessions.begin() as session:
                session.get(Wallet, target.id).gold = 50

    async def send_round(*args, view=None, **kwargs):
        if view is None:
            assert pvp.wager_rows() == [(115, "settled", challenger.id)]
            raise discord_failure
        view.moves.update({challenger.id: "attack", target.id: "attack"})
        view.stop()
        return SimpleNamespace(edit=AsyncMock())

    ctx = SimpleNamespace(
        bot=bot, author=challenger, interaction=SimpleNamespace(id=115),
        respond=AsyncMock(side_effect=respond), send=AsyncMock(),
        channel=SimpleNamespace(send=AsyncMock(side_effect=send_round)),
    )
    if scenario == "busy":
        pvp.simulation.ACTIVE_BATTLES[target.id] = "campaign"
    elif scenario == "cancelled":
        ctx.send.side_effect = asyncio.CancelledError
    elif scenario == "start-failed":
        ctx.send.side_effect = discord_failure
    elif scenario == "result-failed":
        process_round = pvp.simulation.BattleSession.process_round

        def knock_out_target(session, **kwargs):
            outcome = process_round(session, **kwargs)
            session.p1.hp, session.p2.hp = 10, 0
            return outcome

        monkeypatch.setattr(pvp.simulation.BattleSession, "process_round", knock_out_target)

    cog = battle.Battle(bot)
    if scenario == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(cog.battle.callback(cog, ctx, target, 100))
    elif scenario.endswith("failed"):
        with pytest.raises(discord.HTTPException):
            asyncio.run(cog.battle.callback(cog, ctx, target, 100))
    else:
        asyncio.run(cog.battle.callback(cog, ctx, target, 100))

    if scenario == "result-failed":
        assert pvp.balances() == [580, 400, 500]
        assert pvp.wins() == [1, 0, 0]
        assert pvp.quest_progress() == [100, 100, 0]
    else:
        assert pvp.balances() == [500, 50 if scenario == "second-stake-missing" else 500, 500]
        assert pvp.wager_rows() == ([(115, "refunded", None)] if scenario in ("start-failed", "cancelled") else [])
        assert pvp.wins() == pvp.quest_progress() == [0, 0, 0]
    assert pvp.simulation.ACTIVE_BATTLES == ({target.id: "campaign"} if scenario == "busy" else {})


def test_overlapping_pvp_accepts_reserve_the_shared_player_once(pvp_wagers):
    pvp = pvp_wagers
    _, shared, third = pvp.players
    assert run_contending_operations(
        pvp.engine, pvp.sessions, pvp.reserve,
        lambda: pvp.service.reserve_pvp_wager(116, shared, third, 100), locked_table="wallet",
    ) == (True, False)
    assert pvp.balances() == [400, 400, 500]
    assert pvp.wager_rows() == [(115, "active", None)]
    assert pvp.refund()
    assert not pvp.reserve()  # Replaying the same accepted interaction cannot charge again.
    assert pvp.balances() == [500, 500, 500]


@pytest.mark.parametrize("refund_first", [False, True], ids=["settled-first", "cancelled-first"])
def test_pvp_payout_and_refund_can_only_take_one_terminal_path(pvp_wagers, refund_first):
    pvp = pvp_wagers
    assert pvp.reserve()
    operations = (pvp.refund, pvp.settle) if refund_first else (pvp.settle, pvp.refund)
    first, second = run_contending_operations(pvp.engine, pvp.sessions, *operations, locked_table="pvp_wagers")
    if refund_first:
        assert first is True and second is None
        assert pvp.wager_rows() == [(115, "refunded", None)]
        assert pvp.balances() == [500, 500, 500]
        assert pvp.wins() == pvp.quest_progress() == [0, 0, 0]
    else:
        assert first.winner_name == "Challenger" and second is False
        assert pvp.wager_rows() == [(115, "settled", pvp.players[0])]
        assert pvp.balances() == [580, 400, 500]
        assert pvp.wins() == [1, 0, 0]
        assert pvp.quest_progress() == [100, 100, 0]
    assert pvp.settle() is None
    assert not pvp.refund()


def test_pvp_payout_failure_rolls_back_and_expired_wager_recovers_after_restart(pvp_wagers, monkeypatch):
    pvp = pvp_wagers
    assert pvp.reserve()
    with pvp.engine.begin() as connection:
        connection.execute(text("ALTER TABLE user_stats ADD CONSTRAINT no_test_wins CHECK (battles_won = 0)"))
    with pytest.raises(IntegrityError, match="no_test_wins"):
        pvp.settle()
    assert pvp.wager_rows() == [(115, "active", None)]
    assert pvp.balances() == [400, 400, 500]
    assert pvp.wins() == pvp.quest_progress() == [0, 0, 0]

    monkeypatch.setattr(pvp.service, "Session", sessionmaker(bind=pvp.engine))
    assert pvp.service.renew_pvp_wager(115)
    pvp.service.recover_expired_pvp_wagers()
    assert pvp.wager_rows() == [(115, "active", None)]
    with pvp.engine.begin() as connection:
        connection.execute(text("UPDATE pvp_wagers SET expires_at = now() - interval '1 second'"))
    assert not pvp.service.renew_pvp_wager(115)
    assert pvp.settle() is None
    pvp.service.recover_expired_pvp_wagers()
    pvp.service.recover_expired_pvp_wagers()
    assert pvp.wager_rows() == [(115, "refunded", None)]
    assert pvp.balances() == [500, 500, 500]


def test_pvp_double_ko_settles_without_a_payout_or_refund(pvp_wagers):
    pvp = pvp_wagers
    assert pvp.reserve()
    result = pvp.service.settle_pvp_wager(
        115, "Challenger", "Target", SimpleNamespace(hp=0), SimpleNamespace(hp=0),
    )
    assert result.both_dead
    assert pvp.wager_rows() == [(115, "settled", None)]
    assert pvp.balances() == [400, 400, 500]
    assert pvp.wins() == [0, 0, 0]
    assert pvp.quest_progress() == [100, 100, 0]
    assert not pvp.refund()


def test_pvp_wager_migration_downgrade_refunds_only_pending_wagers(pvp_wagers):
    pvp = pvp_wagers
    assert pvp.reserve()
    assert pvp.settle().winner_name == "Challenger"
    assert pvp.service.reserve_pvp_wager(116, pvp.players[0], pvp.players[2], 50)
    assert pvp.balances() == [530, 400, 450]

    config = Config(str(ROOT / "alembic.ini"))
    with pvp.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0009")

    assert pvp.balances() == [580, 400, 500]
    assert pvp.wins() == [1, 0, 0]


@pytest.fixture
def gold_transfer(database, monkeypatch):
    from domain.quests.rules import get_quest_by_id
    from models.users_model import User, UserQuest, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from cogs import economy
    from services import economy_services, quest_services, users_services

    for module in (economy_services, quest_services, users_services):
        monkeypatch.setattr(module, "Session", sessions)

    sender = SimpleNamespace(id=91001, name="Sender", display_name="Sender")
    recipient = SimpleNamespace(id=91002, name="Recipient", display_name="Recipient")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        for player, gold, quest_id in ((sender, 100, "big_spender"), (recipient, 50, "gold_grinder")):
            session.add_all([
                User(user_id=player.id, user_name=player.name, joined=now),
                Wallet(user_id=player.id, gold=gold),
                UserQuest(
                    user_id=player.id,
                    quest_id=quest_id,
                    target=get_quest_by_id(quest_id)["target"],
                    expires_at=now + timedelta(days=1),
                ),
            ])

    tracker = Mock(wraps=economy_services._track_gold_quest)
    monkeypatch.setattr(economy_services, "_track_gold_quest", tracker)
    response_template = Mock(return_value="Transfer response")
    monkeypatch.setattr(economy, "create_response", response_template)
    cog = economy.Economy(SimpleNamespace(user=SimpleNamespace(id=99999)))
    ctx = SimpleNamespace(author=sender, respond=AsyncMock())

    def send(amount):
        asyncio.run(cog.transfer_gold.callback(cog, ctx, recipient, amount))

    return SimpleNamespace(
        engine=engine, sessions=sessions, send=send, respond=ctx.respond,
        response_template=response_template, tracker=tracker,
    )


def gold_transfer_state(engine):
    return (
        values(engine, "SELECT gold FROM wallet ORDER BY user_id"),
        values(engine, "SELECT progress FROM quests ORDER BY user_id"),
    )


@pytest.mark.parametrize(("amount", "credited"), [(1, 1), (19, 19), (20, 19), (39, 38)])
def test_slash_gold_transfer_fee_rounding_and_quests(gold_transfer, amount, credited):
    from utils.emotes import GOLD_EMOJI

    gold_transfer.send(amount)

    assert gold_transfer_state(gold_transfer.engine) == ([100 - amount, 50 + credited], [amount, credited])
    gold_transfer.response_template.assert_called_once_with(
        "transfer_gold", 3, user1="Sender", user2="Recipient", amount=credited,
        user1_gold=100 - amount, user2_gold=50 + credited, coin_emoji=GOLD_EMOJI,
    )
    gold_transfer.respond.assert_awaited_once_with("Transfer response")


def test_slash_gold_transfer_requires_full_requested_amount(gold_transfer):
    from models.users_model import Wallet
    from utils.custom_errors import NotEnoughGoldError

    with gold_transfer.sessions.begin() as session:
        session.get(Wallet, 91001).gold = 19

    gold_transfer.send(20)

    assert gold_transfer_state(gold_transfer.engine) == ([19, 50], [0, 0])
    gold_transfer.tracker.assert_not_called()
    gold_transfer.response_template.assert_not_called()
    gold_transfer.respond.assert_awaited_once_with(str(NotEnoughGoldError(20, 19)))


def test_slash_gold_transfer_rolls_back_if_recipient_credit_fails(gold_transfer):
    with gold_transfer.engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE wallet ADD CONSTRAINT test_reject_credit
            CHECK (user_id <> 91002 OR gold <= 50)
        """))

    with pytest.raises(IntegrityError, match="test_reject_credit"):
        gold_transfer.send(20)

    assert gold_transfer_state(gold_transfer.engine) == ([100, 50], [0, 0])
    gold_transfer.tracker.assert_not_called()
    gold_transfer.respond.assert_not_awaited()


def test_slash_gold_transfer_tracks_quests_only_after_commit(gold_transfer):
    from models.users_model import Wallet

    def fail_commit(session):
        assert session.get(Wallet, 91001).gold == 80
        assert session.get(Wallet, 91002).gold == 69
        raise RuntimeError("Injected transfer commit failure")

    event.listen(gold_transfer.sessions, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="Injected transfer commit failure"):
        gold_transfer.send(20)

    assert gold_transfer_state(gold_transfer.engine) == ([100, 50], [0, 0])
    gold_transfer.tracker.assert_not_called()
    gold_transfer.respond.assert_not_awaited()


@pytest.fixture
def daily_shop_preparation(database, monkeypatch):
    from models.inventory_model import Items
    from models.marketplace_model import ShopDaily

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from services import shop_services

    monkeypatch.setattr(shop_services, "Session", sessions)
    shop_date = date(2040, 1, 2)
    today = Mock(return_value=shop_date)
    monkeypatch.setattr(shop_services, "today", today)

    with sessions.begin() as session:
        session.add_all([
            Items(item_id=item_id, item_name=f"Shop item {item_id}", item_description="Shop fixture",
                  item_rarity="Common", item_price=20)
            for item_id in range(91001, 91012)
        ])
        session.flush()
        session.add_all([
            ShopDaily(shop_type="sell", item_id=91001, price=20, date=shop_date - timedelta(days=1)),
            ShopDaily(shop_type="buyback", item_id=91002, price=7, date=shop_date - timedelta(days=1)),
        ])

    def stock():
        with sessions() as session:
            return session.execute(
                select(ShopDaily.date, ShopDaily.shop_type, ShopDaily.item_id, ShopDaily.price, ShopDaily.is_bonus)
                .order_by(ShopDaily.date, ShopDaily.item_id)
            ).all()

    return SimpleNamespace(
        engine=engine, prepare=shop_services.prepare_daily_shops, today=today, date=shop_date, stock=stock,
    )


def test_daily_shop_preparation_orders_stock_and_keeps_existing_prices(daily_shop_preparation):
    prep = daily_shop_preparation
    prep.prepare()
    prep.today.assert_called_once_with()
    stock = prep.stock()
    sale = [row for row in stock if row.shop_type == "sell"]
    buyback = [row for row in stock if row.shop_type == "buyback"]

    assert {row.date for row in stock} == {prep.date}
    assert len(sale) == 6
    assert len(buyback) == 5
    assert {row.item_id for row in sale}.isdisjoint(row.item_id for row in buyback)
    assert all(row.price == 20 for row in sale)
    assert sum(row.is_bonus for row in buyback) == 1

    prep.prepare()
    assert prep.stock() == stock


def test_daily_shop_preparation_rolls_back_and_can_retry(daily_shop_preparation):
    prep = daily_shop_preparation
    old_stock = prep.stock()
    with prep.engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE shop_daily ADD CONSTRAINT test_reject_buyback
            CHECK (shop_type <> 'buyback' OR date < :shop_date)
        """), {"shop_date": prep.date})

    with pytest.raises(IntegrityError, match="test_reject_buyback"):
        prep.prepare()
    assert prep.stock() == old_stock

    with prep.engine.begin() as connection:
        connection.execute(text("ALTER TABLE shop_daily DROP CONSTRAINT test_reject_buyback"))

    prep.prepare()
    stock = prep.stock()
    assert {row.date for row in stock} == {prep.date}
    assert sum(row.shop_type == "sell" for row in stock) == 6
    assert sum(row.shop_type == "buyback" for row in stock) == 5


@pytest.mark.parametrize("shop_type", ["sell", "buyback"])
def test_bag_of_gold_cannot_enter_or_be_traded_in_daily_shop(database, monkeypatch, shop_type):
    from database.seed_data import ITEMS
    from domain.onboarding.rules import STARTER_GOLD_BAG_ID
    from models.inventory_model import Items
    from models.marketplace_model import ShopDaily

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import shop_services

    shop_date = date(2040, 1, 2)
    monkeypatch.setattr(shop_services, "Session", sessions)
    monkeypatch.setattr(shop_services, "today", lambda: shop_date)
    bag_id = STARTER_GOLD_BAG_ID
    bag = next(row for row in ITEMS if row["item_id"] == bag_id)
    with sessions.begin() as session:
        session.add(Items(**bag))

    shop_services.prepare_daily_shops()
    assert values(engine, "SELECT item_id FROM shop_daily") == []

    # A previously generated listing should also be hidden and unusable.
    with sessions.begin() as session:
        session.add(ShopDaily(shop_type=shop_type, item_id=bag_id, price=5, date=shop_date))

    assert shop_services.db_get_shop_items(shop_type) == []
    if shop_type == "sell":
        reply = shop_services.buy_item(91001, bag_id, 1)
        assert reply.startswith("That item is not currently in shop.")
    else:
        reply = shop_services.sell_item(91001, bag_id, 1)
        assert reply.startswith("I don't need that right now.")


@pytest.fixture(params=["buy", "sell"])
def daily_shop_trade(request, database, monkeypatch):
    from domain.quests.rules import get_quest_by_id
    from models.inventory_model import Inventory, Items
    from models.marketplace_model import ShopDaily
    from models.users_model import UpgradeDefinitions, Upgrades, User, UserQuest, Wallet
    from utils.emotes import GOLD_EMOJI

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from services import economy_services, inventory_services, quest_services, shop_services, users_services

    for module in (economy_services, inventory_services, quest_services, shop_services, users_services):
        monkeypatch.setattr(module, "Session", sessions)

    buying = request.param == "buy"
    user_id, item_id = 91001, 91002
    starting_gold = 30 if buying else 100
    starting_quantity = 0 if buying else 3
    quest_id = "big_spender" if buying else "gold_grinder"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    shop_date = now.date()
    monkeypatch.setattr(shop_services, "today", lambda: shop_date)

    with sessions.begin() as session:
        session.add_all([
            User(user_id=user_id, user_name="Shop Player", joined=now),
            Items(item_id=item_id, item_name="Synthetic item", item_description="Shop fixture", item_rarity="Common"),
            UpgradeDefinitions(upgrade_name="inventory", level=1, cost=0),
            UpgradeDefinitions(upgrade_name="pockets", level=1, cost=0),
        ])
        session.flush()
        session.add_all([
            Wallet(user_id=user_id, gold=starting_gold),
            Upgrades(user_id=user_id, upgrade_name="inventory", level=1),
            Upgrades(user_id=user_id, upgrade_name="pockets", level=1),
            ShopDaily(shop_type="sell" if buying else "buyback", item_id=item_id, price=20 if buying else 7, date=shop_date),
            UserQuest(
                user_id=user_id, quest_id=quest_id, target=get_quest_by_id(quest_id)["target"],
                expires_at=now + timedelta(days=1),
            ),
        ])
        if starting_quantity:
            session.add(Inventory(user_id=user_id, item_id=item_id, item_quantity=starting_quantity))

    def state(session):
        entry = session.get(Inventory, (user_id, item_id))
        return (
            session.get(Wallet, user_id).gold,
            entry.item_quantity if entry else 0,
            session.scalar(select(UserQuest.progress).where(UserQuest.user_id == user_id)),
        )

    def committed_state():
        with sessions() as session:
            return state(session)

    def trade():
        if buying:
            return shop_services.buy_item(user_id, item_id, 1)
        return shop_services.sell_item(user_id, item_id, 2)

    sale_reply = (
        f"Great doing business with you! I transferred your 14 {GOLD_EMOJI}.\n"
        "You can check with `/check wallet` :3"
    )
    return SimpleNamespace(
        engine=engine,
        sessions=sessions,
        trade=trade,
        state=state,
        committed_state=committed_state,
        starting_state=(starting_gold, starting_quantity, 0),
        completed_state=(10, 1, 20) if buying else (114, 1, 14),
        success_reply="Purchase successful" if buying else sale_reply,
        shortage_reply=(
            "Nuh uh! TOO BROKE BRUH. Next time check your wallet before coming here 🔪"
            if buying else "You have only 1... How were you planning to sell me 2?"
        ),
    )


def test_daily_shop_trade_commits_items_gold_and_quest_progress(daily_shop_trade):
    assert daily_shop_trade.trade() == daily_shop_trade.success_reply
    assert daily_shop_trade.committed_state() == daily_shop_trade.completed_state


def test_daily_shop_trade_rolls_back_inventory_if_wallet_write_fails(daily_shop_trade):
    with daily_shop_trade.engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE wallet ADD CONSTRAINT test_shop_wallet_failure CHECK (gold = :balance)"),
            {"balance": daily_shop_trade.starting_state[0]},
        )

    with pytest.raises(IntegrityError, match="test_shop_wallet_failure"):
        daily_shop_trade.trade()

    assert daily_shop_trade.committed_state() == daily_shop_trade.starting_state


def test_daily_shop_trade_rolls_back_gold_inventory_and_quest_if_commit_fails(daily_shop_trade):
    def fail_commit(session):
        assert daily_shop_trade.state(session) == daily_shop_trade.completed_state
        raise RuntimeError("Injected shop commit failure")

    event.listen(daily_shop_trade.sessions, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="Injected shop commit failure"):
        daily_shop_trade.trade()

    assert daily_shop_trade.committed_state() == daily_shop_trade.starting_state


def run_contending_operations(engine, sessions, first_operation, second_operation, *, locked_table):
    first_committing = Event()
    release_first = Event()
    waiting_pids = Queue()

    def pause_first_commit(session):
        first_committing.set()
        if not release_first.wait(15):
            raise TimeoutError("Timed out waiting to release the first transaction")

    def observe_lock(connection, cursor, statement, parameters, context, executemany):
        row_lock = f"FROM {locked_table}" in statement and (
            "FOR UPDATE" in statement or "FOR NO KEY UPDATE" in statement
        )
        write_lock = statement.startswith((f"UPDATE {locked_table} ", f"INSERT INTO {locked_table} "))
        if first_committing.is_set() and (row_lock or write_lock):
            waiting_pids.put(cursor.connection.get_backend_pid())

    event.listen(sessions, "before_commit", pause_first_commit, once=True)
    event.listen(engine, "before_cursor_execute", observe_lock)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(first_operation)
            try:
                assert first_committing.wait(5)
                second = workers.submit(second_operation)
                pid = waiting_pids.get(timeout=5)

                # Wait until PostgreSQL reports that the second transaction is blocked.
                deadline = monotonic() + 5
                with engine.connect() as connection:
                    while not connection.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": pid}):
                        if monotonic() >= deadline:
                            pytest.fail(f"The second transaction never waited for the {locked_table} lock")
                        sleep(0.02)
            finally:
                release_first.set()

            return first.result(timeout=5), second.result(timeout=5)
    finally:
        event.remove(engine, "before_cursor_execute", observe_lock)


@pytest.fixture
def friendship_rollover(database, monkeypatch):
    from models.users_model import Friendship, User

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import friendship_services

    monkeypatch.setattr(friendship_services, "Session", sessions)
    day = date(2026, 12, 12)
    clock = SimpleNamespace(day=day)
    monkeypatch.setattr(friendship_services, "_current_friendship_day", lambda _session: clock.day)
    user_id = 91001
    with sessions.begin() as session:
        session.add(User(user_id=user_id, user_name="Friendship Player", joined=datetime(2025, 1, 1)))

    def seed_prior_day():
        with sessions.begin() as session:
            session.add(Friendship(
                user_id=user_id, friendship_exp=700, daily_exp=50, daily_exp_date=day - timedelta(days=1),
            ))

    def state():
        with sessions() as session:
            friendship = session.get(Friendship, user_id)
            return (friendship.friendship_exp, friendship.daily_exp, friendship.daily_exp_date)

    return SimpleNamespace(
        engine=engine, sessions=sessions, service=friendship_services, seed_prior_day=seed_prior_day,
        state=state, clock=clock, award=lambda amount: friendship_services.add_friendship(user_id, amount),
    )


@pytest.mark.parametrize("existing_friend", [False, True], ids=["first-gifts", "next-utc-day"])
def test_concurrent_friendship_awards_respect_daily_cap(friendship_rollover, existing_friend, monkeypatch):
    friendship = friendship_rollover
    lifetime = 0
    if existing_friend:
        friendship.seed_prior_day()
        lifetime = 700
        assert friendship.service.check_friendship(91001)[0] == "Friend"

    assert run_contending_operations(
        friendship.engine, friendship.sessions, lambda: friendship.award(40), lambda: friendship.award(40),
        locked_table="friendship",
    ) == (40, 10)
    assert friendship.state() == (lifetime + 50, 50, friendship.clock.day)
    assert friendship.award(1) == 0

    # Resume after midnight with a new session factory and no reset job.
    monkeypatch.setattr(friendship.service, "Session", sessionmaker(bind=friendship.engine))
    friendship.clock.day += timedelta(days=1)
    assert friendship.award(4) == 4
    assert friendship.state() == (lifetime + 54, 4, friendship.clock.day)
    assert friendship.service.check_friendship(91001)[0] == ("Friend" if existing_friend else "Stranger")


def test_friendship_rollover_and_award_roll_back_together(friendship_rollover):
    friendship = friendship_rollover
    friendship.seed_prior_day()
    prior = friendship.state()
    with friendship.engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE friendship ADD CONSTRAINT test_friendship_failure CHECK (friendship_exp <= 700)
        """))

    with pytest.raises(IntegrityError, match="test_friendship_failure"):
        friendship.award(3)
    assert friendship.state() == prior

    with friendship.engine.begin() as connection:
        connection.execute(text("ALTER TABLE friendship DROP CONSTRAINT test_friendship_failure"))
    assert friendship.award(3) == 3
    assert friendship.state() == (703, 3, friendship.clock.day)


def test_friendship_migration_keeps_existing_experience(database):
    from models.users_model import User

    engine, _ = database
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0008")
        connection.execute(User.__table__.insert().values(
            user_id=91001, user_name="Established Player", joined=datetime(2025, 1, 1),
        ))
        connection.execute(text("INSERT INTO friendship (user_id, friendship_exp, daily_exp) VALUES (91001, 700, 35)"))

    migrate.upgrade_database(engine)
    with engine.connect() as connection:
        row = connection.execute(text("""
            SELECT friendship_exp, daily_exp, daily_exp_date = (now() AT TIME ZONE 'UTC')::date FROM friendship
        """)).one()
    assert row == (700, 35, True)


def test_signup_retries_grant_the_complete_starter_kit_once(database, monkeypatch):
    from database.seed import seed_core_data
    from domain.onboarding.rules import STARTER_GOLD_BAG_ID
    from models.inventory_model import Inventory
    from models.users_model import User, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    seed_core_data(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import inventory_services, users_services

    monkeypatch.setattr(users_services, "Session", sessions)
    monkeypatch.setattr(inventory_services, "Session", sessions)
    user_id = 91001
    give_item = inventory_services.give_item

    def signup():
        return users_services.add_user(user_id, "New Player")

    def fail_gold_bags(player_id, item_id, amount, **kwargs):
        if item_id == STARTER_GOLD_BAG_ID:
            raise RuntimeError("Injected starter kit failure")
        give_item(player_id, item_id, amount, **kwargs)

    with monkeypatch.context() as failure:
        failure.setattr(inventory_services, "give_item", fail_gold_bags)
        assert not signup()
    with sessions() as session:
        assert session.get(User, user_id) is None
        assert session.get(Wallet, user_id) is None
        assert not session.scalars(select(Inventory).where(Inventory.user_id == user_id)).all()

    assert run_contending_operations(engine, sessions, signup, signup, locked_table="users") == (True, False)
    with sessions() as session:
        player = session.get(User, user_id)
        assert player.energy == 150 and player.starter_given
        assert session.get(Wallet, user_id).gold == 0
        items = dict(session.execute(select(Inventory.item_id, Inventory.item_quantity)
                                     .where(Inventory.user_id == user_id)).all())
        assert items == {164: 1, 183: 2, 3001: 1}
    assert inventory_services.get_inventory(user_id, "New Player", "potion")[0] is None
    with sessions() as session:
        assert session.get(Inventory, (user_id, 164)).item_quantity == 1


@pytest.mark.parametrize("reply", ["yes", "no", None], ids=["accepted", "declined", "timed-out"])
def test_hello_veyra_waits_for_friendship_consent_and_releases_pending_signup(monkeypatch, reply):
    isolate_service_imports(monkeypatch)
    from cogs import profile

    author = SimpleNamespace(id=91001, name="New Player")
    ctx = SimpleNamespace(author=author, channel=object(), send=AsyncMock())
    register = Mock(return_value=True)
    monkeypatch.setattr(profile, "add_user", register)
    monkeypatch.setattr(profile, "is_user", lambda user_id: False)

    async def wait_for(event, *, check, timeout):
        assert event == "message" and timeout == 30
        assert not check(SimpleNamespace(author=object(), channel=ctx.channel, content="yes"))
        assert not check(SimpleNamespace(author=author, channel=object(), content="yes"))
        if reply is None:
            raise asyncio.TimeoutError
        response = SimpleNamespace(author=author, channel=ctx.channel, content=f" {reply.upper()} ")
        assert check(response)
        return response

    cog = profile.Profile(SimpleNamespace(wait_for=wait_for))
    asyncio.run(cog.helloVeyra.callback(cog, ctx))
    assert "wanna be frnds" in ctx.send.await_args_list[0].args[0]
    assert not cog._pending_signups
    if reply == "yes":
        register.assert_called_once_with(author.id, author.name)
        assert "take this flower" in ctx.send.await_args.args[0]
    else:
        register.assert_not_called()


@pytest.mark.parametrize("completed", [False, True], ids=["gets-reminder", "already-complete"])
def test_battle_tutorial_reminder_keeps_challenge_public_and_timeout_unfunded(monkeypatch, completed):
    isolate_service_imports(monkeypatch)
    from cogs import battle
    from utils.embeds.battleembed import BattleRequestView

    starter = SimpleNamespace(id=91001, name="New Player")
    target = SimpleNamespace(id=91002, name="Opponent")
    bot = SimpleNamespace(user=SimpleNamespace(id=10), fetch_user=AsyncMock(side_effect=[starter, target]))
    # Pycord returns a WebhookMessage for the public follow-up after a private response.
    challenge = Mock(spec=discord.Interaction if completed else discord.WebhookMessage)
    edit = AsyncMock()
    if completed:
        challenge.edit_original_response = edit
    else:
        challenge.edit = edit
    responses = [challenge] if completed else [Mock(), challenge]
    ctx = SimpleNamespace(author=starter, bot=bot, send=AsyncMock(), respond=AsyncMock(side_effect=responses))
    lesson = Mock(return_value=completed)
    start = AsyncMock()
    for name, replacement in {
        "is_user": Mock(return_value=True), "check_wallet": Mock(return_value=50),
        "tutorial_completed": lesson, "start_battle_simulation": start,
    }.items():
        monkeypatch.setattr(battle, name, replacement)
    monkeypatch.setattr(BattleRequestView, "wait", AsyncMock(return_value=True))

    cog = battle.Battle(bot)
    asyncio.run(cog.battle.callback(cog, ctx, target, 10))

    lesson.assert_called_once_with(starter.id, battle.TutorialType.BATTLE)
    assert ctx.respond.await_count == (1 if completed else 2)
    if not completed:
        reminder = ctx.respond.await_args_list[0]
        assert reminder.kwargs == {"ephemeral": True}
        assert "/tutorial battle" in reminder.args[0]
    assert not ctx.respond.await_args.kwargs.get("ephemeral")
    assert ctx.respond.await_args.kwargs["content"] == f"<@{target.id}>"
    edit.assert_awaited_once_with(content="⏰ Challenge timed out.", view=None)
    start.assert_not_awaited()
    ctx.send.assert_awaited_once_with("No response. Challenge expired.")


def test_concurrent_daily_shop_trades_cannot_overspend_or_oversell(daily_shop_trade):
    first, second = run_contending_operations(
        daily_shop_trade.engine, daily_shop_trade.sessions,
        daily_shop_trade.trade, daily_shop_trade.trade, locked_table="wallet",
    )
    assert first == daily_shop_trade.success_reply
    assert second == daily_shop_trade.shortage_reply
    assert daily_shop_trade.committed_state() == daily_shop_trade.completed_state


@pytest.fixture
def marketplace(database, monkeypatch):
    from domain.quests.rules import get_quest_by_id
    from models.inventory_model import Inventory, Items
    from models.marketplace_model import Marketplace
    from models.users_model import GameEvent, UpgradeDefinitions, Upgrades, User, UserQuest, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import (
        economy_services, game_events_services, inventory_services, marketplace_services,
        quest_services, users_services,
    )

    for module in (
        economy_services, game_events_services, inventory_services, marketplace_services,
        quest_services, users_services,
    ):
        monkeypatch.setattr(module, "Session", sessions)

    seller, buyer, other_buyer, item_id = 91001, 91002, 91003, 91004
    players = [(seller, 100, "market_merchant"), (buyer, 200, "bargain_hunter"), (other_buyer, 200, "bargain_hunter")]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add(Items(
            item_id=item_id, item_name="Synthetic item", item_description="Marketplace fixture", item_rarity="Common",
        ))
        for upgrade_name in ("inventory", "pockets"):
            session.add(UpgradeDefinitions(upgrade_name=upgrade_name, level=1, cost=0))
        for user_id, _, _ in players:
            session.add(User(user_id=user_id, user_name=f"Player {user_id}", joined=now))
        session.flush()
        for user_id, gold, quest_id in players:
            session.add(Wallet(user_id=user_id, gold=gold))
            for upgrade_name in ("inventory", "pockets"):
                session.add(Upgrades(user_id=user_id, upgrade_name=upgrade_name, level=1))
            session.add(UserQuest(
                user_id=user_id, quest_id=quest_id, target=get_quest_by_id(quest_id)["target"],
                expires_at=now + timedelta(days=1),
            ))
        session.add(Inventory(user_id=seller, item_id=item_id, item_quantity=5))

    def create(quantity=3, price=20):
        return marketplace_services.create_listing(seller, item_id, quantity, price)

    def cancel(listing_id):
        return marketplace_services.remove_listing(seller, listing_id)

    def state():
        with sessions() as session:
            return SimpleNamespace(
                gold=dict(session.execute(select(Wallet.user_id, Wallet.gold)).all()),
                inventory=dict(session.execute(select(Inventory.user_id, Inventory.item_quantity)).all()),
                listings={
                    listing_id: (quantity, price)
                    for listing_id, quantity, price in session.execute(
                        select(Marketplace.listing_id, Marketplace.quantity, Marketplace.price)
                    )
                },
                quests=dict(session.execute(select(UserQuest.user_id, UserQuest.progress)).all()),
                events=session.execute(select(GameEvent.user_id, GameEvent.event_type).order_by(GameEvent.id)).all(),
            )

    return SimpleNamespace(
        engine=engine, sessions=sessions, seller=seller, buyer=buyer, other_buyer=other_buyer, item_id=item_id,
        create=create, buy=marketplace_services.buy_listed_item, cancel=cancel, state=state,
    )


@pytest.mark.parametrize("gold_quests", [False, True], ids=["item-quests", "gold-quests"])
def test_marketplace_trade_lifecycle_preserves_prices_fees_and_quests(marketplace, gold_quests):
    from models.users_model import UserQuest
    from utils.emotes import GOLD_EMOJI

    if gold_quests:
        with marketplace.sessions.begin() as session:
            seller_quest = session.scalar(select(UserQuest).where(UserQuest.user_id == marketplace.seller))
            buyer_quest = session.scalar(select(UserQuest).where(UserQuest.user_id == marketplace.buyer))
            seller_quest.quest_id, seller_quest.target = "gold_grinder", 500
            buyer_quest.quest_id, buyer_quest.target = "big_spender", 1000

    listing_id = marketplace.create()
    assert listing_id > 0
    listed = marketplace.state()
    assert listed.inventory == {marketplace.seller: 2}
    assert listed.listings == {listing_id: (3, 20)}

    reply = marketplace.buy(marketplace.buyer, listing_id, 2)
    assert reply == f"Successfully bought 2×Synthetic item from <@{marketplace.seller}> for 40 {GOLD_EMOJI}"
    bought = marketplace.state()
    assert bought.gold == {marketplace.seller: 137, marketplace.buyer: 160, marketplace.other_buyer: 200}
    assert bought.inventory == {marketplace.seller: 2, marketplace.buyer: 2}
    assert bought.listings == {listing_id: (1, 20)}
    assert bought.quests[marketplace.seller] == (37 if gold_quests else 2)
    assert bought.quests[marketplace.buyer] == (40 if gold_quests else 2)
    assert bought.events == [(marketplace.buyer, "marketplace_purchase"), (marketplace.seller, "marketplace_sale")]

    assert marketplace.cancel(listing_id) == "Your listing for Synthetic item ×1 has been removed and refunded successfully!"
    cancelled = marketplace.state()
    assert cancelled.inventory == {marketplace.seller: 3, marketplace.buyer: 2}
    assert cancelled.listings == {}
    assert cancelled.gold == bought.gold
    assert cancelled.quests == bought.quests
    assert cancelled.events == bought.events


@pytest.mark.parametrize("price", [0, 1])
def test_marketplace_settles_listings_with_zero_seller_proceeds(marketplace, price):
    listing_id = marketplace.create(quantity=1, price=price)

    assert marketplace.buy(marketplace.buyer, listing_id, 1).startswith("Successfully bought")
    bought = marketplace.state()
    assert bought.gold == {marketplace.seller: 100, marketplace.buyer: 200 - price, marketplace.other_buyer: 200}
    assert bought.inventory == {marketplace.seller: 4, marketplace.buyer: 1}
    assert bought.listings == {}
    assert bought.quests[marketplace.seller] == bought.quests[marketplace.buyer] == 1


@pytest.mark.parametrize("quantity", [0, -1])
def test_marketplace_free_listing_rejects_nonpositive_quantities(marketplace, quantity):
    from utils.custom_errors import NegativeGoldError

    listing_id = marketplace.create(quantity=1, price=0)
    starting = marketplace.state()

    with pytest.raises(NegativeGoldError):
        marketplace.buy(marketplace.buyer, listing_id, quantity)

    assert marketplace.state() == starting


@pytest.mark.parametrize("op", ["purchase", "cancellation"])
def test_marketplace_full_inventory_leaves_listing_and_wallets_untouched(marketplace, op):
    from models.inventory_model import Inventory
    from utils.custom_errors import FullInventoryError

    listing_id = marketplace.create()
    with marketplace.sessions.begin() as session:
        if op == "purchase":
            session.add(Inventory(user_id=marketplace.buyer, item_id=marketplace.item_id, item_quantity=200))
        else:
            session.get(Inventory, (marketplace.seller, marketplace.item_id)).item_quantity = 200
    starting = marketplace.state()

    if op == "purchase":
        with pytest.raises(FullInventoryError):
            marketplace.buy(marketplace.buyer, listing_id, 2)
    else:
        assert marketplace.cancel(listing_id) == "Can't remove the listing as there is no space for items in inventory"
    assert marketplace.state() == starting


def test_marketplace_insufficient_funds_leave_listing_untouched(marketplace):
    from models.users_model import Wallet
    from utils.custom_errors import NotEnoughGoldError

    listing_id = marketplace.create()
    with marketplace.sessions.begin() as session:
        session.get(Wallet, marketplace.buyer).gold = 39
    starting = marketplace.state()

    assert marketplace.buy(marketplace.buyer, listing_id, 2) == str(NotEnoughGoldError(40, "gold"))
    assert marketplace.state() == starting


@pytest.mark.parametrize("op", ["create", "purchase", "cancellation"])
def test_marketplace_operation_rolls_back_on_commit_failure(marketplace, op):
    if op != "create":
        listing_id = marketplace.create()
    starting = marketplace.state()

    def fail_commit(session):
        session.flush()
        raise RuntimeError("Injected marketplace commit failure")

    event.listen(marketplace.sessions, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="Injected marketplace commit failure"):
        if op == "create":
            marketplace.create()
        elif op == "purchase":
            marketplace.buy(marketplace.buyer, listing_id, 2)
        else:
            marketplace.cancel(listing_id)

    assert marketplace.state() == starting


def test_marketplace_purchase_rolls_back_when_seller_credit_fails(marketplace):
    listing_id = marketplace.create()
    with marketplace.engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE wallet ADD CONSTRAINT test_market_credit_failure
            CHECK (user_id <> :seller OR gold <= 100)
        """), {"seller": marketplace.seller})
    starting = marketplace.state()

    with pytest.raises(IntegrityError, match="test_market_credit_failure"):
        marketplace.buy(marketplace.buyer, listing_id, 2)

    assert marketplace.state() == starting


def test_marketplace_failed_refund_preserves_listing_and_reply(marketplace):
    listing_id = marketplace.create()
    with marketplace.engine.begin() as connection:
        connection.execute(text("""
            ALTER TABLE inventory ADD CONSTRAINT test_market_refund_failure
            CHECK (item_quantity <= 2)
        """))
    starting = marketplace.state()

    assert marketplace.cancel(listing_id) == "Failed to refund items — please contact support."
    assert marketplace.state() == starting


def test_concurrent_marketplace_buyers_cannot_exceed_listing_stock(marketplace):
    listing_id = marketplace.create()
    first, second = run_contending_operations(
        marketplace.engine, marketplace.sessions,
        lambda: marketplace.buy(marketplace.buyer, listing_id, 2),
        lambda: marketplace.buy(marketplace.other_buyer, listing_id, 2),
        locked_table="marketplace",
    )

    assert first.startswith("Successfully bought")
    assert second == "Only 1 are in stock; you can't buy 2"
    bought = marketplace.state()
    assert bought.gold == {marketplace.seller: 137, marketplace.buyer: 160, marketplace.other_buyer: 200}
    assert bought.inventory == {marketplace.seller: 2, marketplace.buyer: 2}
    assert bought.listings == {listing_id: (1, 20)}
    assert bought.quests[marketplace.other_buyer] == 0


@pytest.mark.parametrize("cancel_first", [False, True], ids=["purchase-first", "cancel-first"])
def test_concurrent_marketplace_purchase_and_cancel_use_current_stock(marketplace, cancel_first):
    starting = marketplace.state()
    listing_id = marketplace.create()

    def buy():
        return marketplace.buy(marketplace.buyer, listing_id, 2)

    def cancel():
        return marketplace.cancel(listing_id)

    operations = (cancel, buy) if cancel_first else (buy, cancel)
    first, second = run_contending_operations(
        marketplace.engine, marketplace.sessions, *operations, locked_table="marketplace",
    )

    if cancel_first:
        assert first == "Your listing for Synthetic item ×3 has been removed and refunded successfully!"
        assert second == f"There is currently no listing available with ID {listing_id}"
        assert marketplace.state() == starting
    else:
        assert first.startswith("Successfully bought")
        assert second == "Your listing for Synthetic item ×1 has been removed and refunded successfully!"
        traded = marketplace.state()
        assert traded.listings == {}
        assert traded.inventory == {marketplace.seller: 3, marketplace.buyer: 2}
        assert traded.gold == {marketplace.seller: 137, marketplace.buyer: 160, marketplace.other_buyer: 200}


def test_concurrent_marketplace_cancellations_refund_once(marketplace):
    starting = marketplace.state()
    listing_id = marketplace.create()

    def cancel():
        return marketplace.cancel(listing_id)

    first, second = run_contending_operations(
        marketplace.engine, marketplace.sessions, cancel, cancel, locked_table="marketplace",
    )
    assert first == "Your listing for Synthetic item ×3 has been removed and refunded successfully!"
    assert second == f"No listing found with ID {listing_id}."
    assert marketplace.state() == starting


def test_concurrent_marketplace_creates_respect_seller_listing_limit(marketplace):
    def create():
        return marketplace.create(quantity=1)

    for _ in range(3):
        assert create() > 0

    first, second = run_contending_operations(
        marketplace.engine, marketplace.sessions, create, create, locked_table="users",
    )
    listed = marketplace.state()
    assert first in listed.listings and second == -1
    assert len(listed.listings) == 4
    assert listed.inventory == {marketplace.seller: 1}



@pytest.fixture
def item_use(database, monkeypatch):
    from database.seed import seed_core_data
    from models.inventory_model import Inventory
    from models.users_model import Invites, User, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    seed_core_data(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from cogs import inventory
    from services import economy_services, exp_services, inventory_services, refferal_services
    from utils import itemname_to_id

    for module in (economy_services, exp_services, inventory_services, refferal_services, itemname_to_id):
        monkeypatch.setattr(module, "Session", sessions)
    monkeypatch.setattr(itemname_to_id, "item_name_to_id", itemname_to_id.load_item_map())

    user_id, inviter_id = 91001, 91002
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add_all([
            User(user_id=user_id, user_name="Item user", joined=now, exp=100, level=2, energy=20),
            User(user_id=inviter_id, user_name="Inviter", joined=now),
        ])
        session.flush()
        session.add_all([
            Invites(inviter_id=inviter_id, invited_id=user_id),
            Wallet(user_id=user_id, gold=50),
        ])

    def stock(item_id, quantity=1):
        with sessions.begin() as session:
            session.add(Inventory(user_id=user_id, item_id=item_id, item_quantity=quantity))

    def state():
        with sessions() as session:
            user = session.get(User, user_id)
            return {
                "exp": user.exp,
                "level": user.level,
                "energy": user.energy,
                "referral": session.get(Invites, (inviter_id, user_id)).rewarded,
                "gold": session.get(Wallet, user_id).gold,
                "inventory": dict(session.execute(
                    select(Inventory.item_id, Inventory.item_quantity).where(Inventory.user_id == user_id)
                ).all()),
            }

    def use(item_name, *, send=None):
        async def invoke():
            ctx = SimpleNamespace(
                author=SimpleNamespace(id=user_id, mention=f"<@{user_id}>"),
                send=send if send is not None else AsyncMock(),
            )
            cog = inventory.Inventory(None)
            await cog.use.callback(cog, ctx, item_name=item_name)
            ctx.send.assert_awaited()
            return ctx.send.await_args_list[0].args[0]

        return asyncio.run(invoke())

    return SimpleNamespace(
        engine=engine, sessions=sessions, user_id=user_id, stock=stock, state=state, use=use,
    )


@pytest.fixture(params=[
    pytest.param((181, "Potion of EXP", 500, 5, True, "You drank a Potion of EXP and gained 500 EXP!"),
                 id="potion"),
    pytest.param((182, "Jar of EXP", 2000, 8, True, "You used a Jar of EXP and gained 2000 EXP!"),
                 id="jar"),
])
def exp_item_use(request, item_use):
    item_id, item_name, amount, level, referral, response = request.param
    return SimpleNamespace(
        items=item_use, item_id=item_id, amount=amount,
        use=lambda send=None: item_use.use(item_name, send=send), response=response,
        progression={"exp": 100 + amount, "level": level, "energy": 35, "referral": referral},
        shortage=f"You don't have any {item_name} left....",
    )


def test_exp_item_use_grants_exp_and_level_rewards(exp_item_use):
    case = exp_item_use
    case.items.stock(case.item_id)
    starting = case.items.state()

    assert case.use() == case.response
    expected = starting | case.progression | {"inventory": {}}
    assert case.items.state() == expected

    assert case.use() == case.shortage
    assert case.items.state() == expected


@pytest.mark.parametrize(
    ("table", "check"),
    [
        pytest.param("users", "exp <= 100", id="exp-write-fails"),
        pytest.param("inventory", "item_quantity >= 2", id="inventory-write-fails"),
    ],
)
def test_exp_item_use_rolls_back_failed_write_and_can_retry(exp_item_use, table, check):
    case = exp_item_use
    case.items.stock(case.item_id, quantity=2)
    starting = case.items.state()
    with case.items.engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT reject_exp_item_use CHECK ({check})"))

    send = AsyncMock()
    with pytest.raises(IntegrityError, match="reject_exp_item_use"):
        case.use(send=send)

    send.assert_not_awaited()
    assert case.items.state() == starting

    with case.items.engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT reject_exp_item_use"))

    assert case.use() == case.response
    assert case.items.state() == starting | case.progression | {"inventory": {case.item_id: 1}}


def test_concurrent_exp_item_uses_can_consume_last_item_only_once(exp_item_use):
    case = exp_item_use
    case.items.stock(case.item_id)
    starting = case.items.state()

    first, second = run_contending_operations(
        case.items.engine, case.items.sessions, case.use, case.use, locked_table="users",
    )
    assert (first, second) == (case.response, case.shortage)
    assert case.items.state() == starting | case.progression | {"inventory": {}}


def test_exp_item_use_below_next_level_preserves_energy(exp_item_use):
    from models.users_model import User

    case = exp_item_use
    case.items.stock(case.item_id)
    with case.items.sessions.begin() as session:
        user = session.get(User, case.items.user_id)
        user.exp = 48000
        user.level = 22
    starting = case.items.state()

    send = AsyncMock()
    assert case.use(send=send) == case.response
    send.assert_awaited_once_with(case.response)
    assert case.items.state() == starting | {"exp": 48000 + case.amount, "inventory": {}}


@pytest.mark.parametrize("notification_fails", [False, True], ids=["delivered", "send-fails"])
def test_exp_item_level_notification_follows_commit(exp_item_use, notification_fails, caplog):
    case = exp_item_use
    case.items.stock(case.item_id)
    expected = case.items.state() | case.progression | {"inventory": {}}
    states_during_announcement = []

    async def send_message(message):
        if message != case.response:
            states_during_announcement.append(case.items.state())
            if notification_fails:
                raise RuntimeError("Injected Discord notification failure")

    send = AsyncMock(side_effect=send_message)
    assert case.use(send=send) == case.response

    assert send.await_count == 2
    announcement = send.await_args_list[1].args[0]
    assert f"<@{case.items.user_id}>" in announcement
    assert str(case.progression["level"]) in announcement
    assert states_during_announcement == [expected]
    assert case.items.state() == expected
    if notification_fails:
        assert "Failed to send level-up notification" in caplog.text


def test_use_bag_of_gold_still_uses_its_existing_handler(item_use):
    item_use.stock(183)
    starting = item_use.state()

    assert "found 100" in item_use.use("Bag of Gold")
    assert item_use.state() == starting | {"gold": 150, "inventory": {}}


@pytest.mark.parametrize("source", ["chat", "command"])
@pytest.mark.parametrize("outcome", ["level-up", "below-threshold", "commit-fails", "send-fails"])
def test_chat_and_command_level_notifications_follow_commit(item_use, monkeypatch, source, outcome, caplog):
    from cogs import exp as exp_cog
    from models.users_model import User
    from utils import chatexp

    monkeypatch.setattr(chatexp, "on_cooldown", {})
    monkeypatch.setattr(exp_cog, "user_cooldowns", {})
    monkeypatch.setattr(exp_cog, "add_friendship", Mock())
    monkeypatch.setattr(chatexp.random, "randint", lambda low, high: high)

    amount = 2 if source == "chat" else 20
    user_id = item_use.user_id
    crosses_threshold = outcome != "below-threshold"
    with item_use.sessions.begin() as session:
        user = session.get(User, user_id)
        user.exp = 600 - amount if crosses_threshold else 400
        user.level = 4

    starting = item_use.state()
    expected = starting | {"exp": starting["exp"] + amount}
    if crosses_threshold:
        expected |= {"level": 5, "energy": 35, "referral": True}
    states_during_announcement = []

    async def send_message(message):
        states_during_announcement.append(item_use.state())
        if outcome == "send-fails":
            raise RuntimeError("Injected Discord notification failure")

    if outcome == "commit-fails":
        def fail_commit(session):
            raise RuntimeError("Injected EXP commit failure")

        event.listen(item_use.sessions, "before_commit", fail_commit, once=True)

    author = SimpleNamespace(id=user_id, mention=f"<@{user_id}>", bot=False)
    ctx = SimpleNamespace(author=author, send=AsyncMock(side_effect=send_message))
    grant = chatexp.chatexp if source == "chat" else exp_cog.Exp(None).on_command_completion

    async def run():
        await grant(ctx)
        await grant(ctx)  # The existing cooldown still applies.

    asyncio.run(run())

    if outcome == "commit-fails":
        assert item_use.state() == starting
        ctx.send.assert_not_awaited()
    else:
        assert item_use.state() == expected
        if crosses_threshold:
            ctx.send.assert_awaited_once()
            announcement = ctx.send.await_args.args[0]
            assert author.mention in announcement
            assert "5" in announcement
            assert states_during_announcement == [expected]
        else:
            ctx.send.assert_not_awaited()
        if outcome == "send-fails":
            assert "Failed to send level-up notification" in caplog.text


@pytest.fixture
def wordle_cog(monkeypatch):
    isolate_service_imports(monkeypatch)
    from cogs import games

    cog = games.Games(SimpleNamespace(wait_for=AsyncMock()))
    cog.wordle_sessions = {}
    return cog


@pytest.mark.parametrize("dictionary", [None, b"", b"apple\n12345", b"\xff"],
                         ids=["missing", "empty", "malformed", "invalid-encoding"])
def test_wordle_rejects_unavailable_dictionary_before_starting(wordle_cog, tmp_path, monkeypatch, dictionary, caplog):
    from utils import solver

    path = tmp_path / "dictionary"
    if dictionary is not None:
        path.write_bytes(dictionary)
    monkeypatch.setattr(solver, "WORDLE_DICTIONARY", path)

    author = SimpleNamespace(id=1, name="Player")
    ctx = SimpleNamespace(author=author, send=AsyncMock(), defer=AsyncMock(), respond=AsyncMock())
    asyncio.run(wordle_cog.solve_wordle.callback(wordle_cog, ctx))
    asyncio.run(wordle_cog.wordle_hint.callback(wordle_cog, ctx, guess1="adieu", pattern1="20000"))

    ctx.send.assert_awaited_once()
    ctx.respond.assert_awaited_once()
    assert "Try me again later" in ctx.send.await_args.args[0]
    assert ctx.respond.await_args.args == ctx.send.await_args.args
    assert not ctx.send.return_value.create_thread.called
    wordle_cog.bot.wait_for.assert_not_awaited()
    assert not wordle_cog.wordle_sessions
    assert caplog.text.count("Wordle dictionary unavailable") == 2


def test_wordle_commands_use_bundled_dictionary_outside_checkout_directory(wordle_cog, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    author = SimpleNamespace(id=1, name="Player")
    thread = SimpleNamespace(send=AsyncMock())
    message = SimpleNamespace(create_thread=AsyncMock(return_value=thread))
    ctx = SimpleNamespace(author=author, send=AsyncMock(return_value=message), defer=AsyncMock(), respond=AsyncMock())
    wordle_cog.bot.wait_for.side_effect = [
        SimpleNamespace(content=feedback) for feedback in ("oops", "20000", "22222")
    ]

    asyncio.run(wordle_cog.solve_wordle.callback(wordle_cog, ctx))
    asyncio.run(wordle_cog.wordle_hint.callback(wordle_cog, ctx, guess1="aback", pattern1="22222"))

    message.create_thread.assert_awaited_once()
    messages = [call.args[0] for call in thread.send.await_args_list]
    assert messages.count("Guess: adieu") == 2
    assert any(message.startswith("Guess: a") and message != "Guess: adieu" for message in messages)
    assert messages[-1] == "Congratulations 🎉"
    ctx.respond.assert_awaited_once_with("Try: *ABACK*")
    assert not wordle_cog.wordle_sessions


@pytest.fixture
def quest_claim(database, monkeypatch):
    from domain.quests.rules import get_quest_by_id
    from models.inventory_model import Inventory, Items
    from models.users_model import Invites, User, UserQuest, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from cogs import games
    from services import exp_services, quest_services, refferal_services

    for module in (games, exp_services, refferal_services):
        monkeypatch.setattr(module, "Session", sessions)

    user_id, inviter_id = 91001, 91002
    quest_config = get_quest_by_id("box_addict")
    active_config = get_quest_by_id("gold_grinder")
    item_id = 179
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add_all([
            User(user_id=user_id, user_name="Quest player", joined=now, exp=450, level=4, energy=20),
            User(user_id=inviter_id, user_name="Inviter", joined=now),
            Items(item_id=item_id, item_name="Platinum Box", item_description="Quest reward", item_rarity="Legendary"),
        ])
        session.flush()
        completed = UserQuest(
            user_id=user_id, quest_id=quest_config["id"], progress=7, target=7,
            started_at=now, expires_at=now + timedelta(days=1), completed=True, completed_at=now,
        )
        active = UserQuest(
            user_id=user_id, quest_id=active_config["id"], target=active_config["target"],
            started_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        )
        session.add_all([completed, active, Invites(inviter_id=inviter_id, invited_id=user_id),
                         Wallet(user_id=user_id, gold=50)])
        session.flush()
        quest_row_id, active_row_id = completed.id, active.id

    async def open_view():
        ctx = SimpleNamespace(author=SimpleNamespace(id=user_id), defer=AsyncMock(), respond=AsyncMock())
        cog = games.Games(None)
        await cog.quest.callback(cog, ctx)
        return ctx.respond.await_args.kwargs["view"]

    async def click(view, *, notify=None):
        response = SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock())
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=user_id, mention=f"<@{user_id}>"),
            response=response,
            followup=SimpleNamespace(send=notify if notify is not None else AsyncMock()),
        )
        await view.children[0].callback(interaction)
        return response

    def claim():
        async def run():
            return await click(games.ClaimRewardView(user_id, quest_row_id, quest_config))
        return asyncio.run(run())

    def state():
        with sessions() as session:
            user = session.get(User, user_id)
            inventory = session.get(Inventory, (user_id, item_id))
            return {
                "gold": session.get(Wallet, user_id).gold,
                "exp": user.exp,
                "level": user.level,
                "energy": user.energy,
                "boxes": inventory.item_quantity if inventory else 0,
                "claimed": session.get(UserQuest, quest_row_id).rewards_claimed,
                "progress": session.get(UserQuest, active_row_id).progress,
                "referral": session.get(Invites, (inviter_id, user_id)).rewarded,
            }

    return SimpleNamespace(
        engine=engine, sessions=sessions, user_id=user_id, quest_services=quest_services,
        now=now, open_view=open_view, click=click, claim=claim, state=state,
        paid_state=dict(gold=450, exp=630, level=5, energy=35, boxes=1, claimed=True, progress=400, referral=True),
    )


@pytest.mark.parametrize("notification_fails", [False, True], ids=["delivered", "send-fails"])
def test_quest_reward_claim_commits_all_rewards_and_progression(quest_claim, notification_fails, caplog):
    states_during_announcement = []

    async def send_notice(message):
        states_during_announcement.append(quest_claim.state())
        if notification_fails:
            raise RuntimeError("Injected Discord notification failure")

    notify = AsyncMock(side_effect=send_notice)

    async def run():
        return await quest_claim.click(await quest_claim.open_view(), notify=notify)

    response = asyncio.run(run())
    response.edit_message.assert_awaited_once()
    assert response.edit_message.await_args.kwargs["embed"].title == "🎉 Quest Complete: Box Addict"
    notify.assert_awaited_once()
    assert f"<@{quest_claim.user_id}>" in notify.await_args.args[0]
    assert "5" in notify.await_args.args[0]
    assert states_during_announcement == [quest_claim.paid_state]
    assert quest_claim.state() == quest_claim.paid_state
    if notification_fails:
        assert "Failed to send level-up notification" in caplog.text


def test_concurrent_quest_reward_claims_pay_once_and_only_for_the_displayed_quest(quest_claim):
    from models.users_model import UserQuest

    now = quest_claim.now
    with quest_claim.sessions.begin() as session:
        older = UserQuest(
            user_id=quest_claim.user_id, quest_id="box_addict", progress=7, target=7,
            expires_at=now, completed=True, completed_at=now - timedelta(days=1),
        )
        session.add(older)
        session.flush()
        older_id = older.id

    first, second = run_contending_operations(
        quest_claim.engine, quest_claim.sessions, quest_claim.claim, quest_claim.claim, locked_table="quests",
    )
    first.edit_message.assert_awaited_once()
    second.send_message.assert_awaited_once_with("No rewards to claim!", ephemeral=True)
    assert quest_claim.state() == quest_claim.paid_state
    with quest_claim.sessions() as session:
        assert not session.get(UserQuest, older_id).rewards_claimed


@pytest.mark.parametrize("failure", ["item-grant", "inventory-constraint", "commit"])
def test_quest_reward_failure_rolls_back_and_same_button_can_retry(quest_claim, monkeypatch, failure, caplog):
    starting = quest_claim.state()
    if failure == "inventory-constraint":
        with quest_claim.engine.begin() as connection:
            connection.execute(text("ALTER TABLE inventory ADD CONSTRAINT reject_quest_item CHECK (item_id <> 179)"))

    def fail(*args, **kwargs):
        raise RuntimeError("Injected quest claim failure")

    async def run():
        view = await quest_claim.open_view()
        notify = AsyncMock()
        with monkeypatch.context() as patch:
            if failure == "item-grant":
                patch.setattr(quest_claim.quest_services, "give_item", fail)
            elif failure == "commit":
                event.listen(quest_claim.sessions, "before_commit", fail, once=True)
            response = await quest_claim.click(view, notify=notify)

        notify.assert_not_awaited()
        response.edit_message.assert_not_awaited()
        response.send_message.assert_awaited_once()
        assert response.send_message.await_args.kwargs["ephemeral"] is True
        assert not view.is_finished()
        assert "Failed to claim quest" in caplog.text
        assert quest_claim.state() == starting

        if failure == "inventory-constraint":
            with quest_claim.engine.begin() as connection:
                connection.execute(text("ALTER TABLE inventory DROP CONSTRAINT reject_quest_item"))
        response = await quest_claim.click(view, notify=notify)
        response.edit_message.assert_awaited_once()
        notify.assert_awaited_once()
        assert quest_claim.state() == quest_claim.paid_state

    asyncio.run(run())


@pytest.fixture
def referrals(database, monkeypatch):
    from database.seed import seed_core_data
    from models.inventory_model import Inventory
    from models.users_model import Invites, ReferralDelivery, ReferralRewardClaim, User, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    seed_core_data(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from cogs import profile
    from services import exp_services, referral_notifications, refferal_services

    for module in (referral_notifications, refferal_services):
        monkeypatch.setattr(module, "Session", sessions)
    monkeypatch.setattr(refferal_services, "INVITE_CACHE", {})
    monkeypatch.setattr(refferal_services, "_invite_cache_lock", asyncio.Lock())

    inviter, other_inviter = 91001, 91002
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add_all([
            User(user_id=inviter, user_name="Inviter", joined=now, wallet=Wallet(gold=50, chip=10)),
            User(user_id=other_inviter, user_name="Other inviter", joined=now, wallet=Wallet()),
        ])

    def seed_invitee(invited_id):
        refferal_services.add_new_invite(inviter, invited_id)
        with sessions.begin() as session:
            session.add(User(
                user_id=invited_id, user_name=f"Sprout {invited_id - 92000}", joined=now, exp=599, level=4,
            ))

    def qualify(count):
        for invited_id in range(92001, 92001 + count):
            seed_invitee(invited_id)
            with sessions.begin() as session:
                assert exp_services.give_exp(session, invited_id, 1) == 5

    def invites():
        with sessions() as session:
            return session.execute(
                select(Invites.inviter_id, Invites.invited_id, Invites.rewarded).order_by(Invites.invited_id)
            ).all()

    def state():
        with sessions() as session:
            return (
                session.get(Wallet, inviter).chip,
                dict(session.execute(
                    select(Inventory.item_id, Inventory.item_quantity).where(Inventory.user_id == inviter)
                ).all()),
                session.scalars(
                    select(ReferralRewardClaim.milestone)
                    .where(ReferralRewardClaim.user_id == inviter)
                    .order_by(ReferralRewardClaim.milestone)
                ).all(),
            )

    def deliveries():
        with sessions() as session:
            return session.scalars(select(ReferralDelivery).order_by(ReferralDelivery.id)).all()

    def make_deliveries_due():
        with engine.begin() as connection:
            connection.execute(text("""
                UPDATE referral_deliveries SET available_at = now() - interval '1 second'
                WHERE completed_at IS NULL
            """))

    def view_progress(bot):
        async def run():
            ctx = SimpleNamespace(
                author=SimpleNamespace(id=inviter, name="Inviter"), respond=AsyncMock(),
            )
            cog = profile.Profile(bot)
            assert all(option.name != "claim" for option in cog.invite.options)
            await cog.invite.callback(cog, ctx)
            return ctx.respond.await_args.kwargs["embed"]

        return asyncio.run(run())

    return SimpleNamespace(
        engine=engine, sessions=sessions, inviter=inviter, other_inviter=other_inviter,
        service=refferal_services, worker=referral_notifications, give_exp=exp_services.give_exp, now=now,
        seed_invitee=seed_invitee, qualify=qualify, invites=invites, state=state,
        deliveries=deliveries, make_deliveries_due=make_deliveries_due, view_progress=view_progress,
        award=lambda: refferal_services.award_referral_rewards(inviter),
        run=lambda bot: asyncio.run(referral_notifications.process_referrals(bot)),
    )


def referral_bot(guild=None):
    user = SimpleNamespace(id=91001, send=AsyncMock(return_value=SimpleNamespace(id=1, edit=AsyncMock())))
    return SimpleNamespace(get_guild=Mock(return_value=guild), fetch_user=AsyncMock(return_value=user)), user


def test_referral_registration_keeps_the_first_registered_inviter(referrals):
    service = referrals.service
    invited_id = 92001
    service.add_new_invite(99999, invited_id)
    service.add_new_invite(referrals.inviter, referrals.inviter)
    assert referrals.invites() == []

    run_contending_operations(
        referrals.engine, referrals.sessions,
        lambda: service.add_new_invite(referrals.inviter, invited_id),
        lambda: service.add_new_invite(referrals.other_inviter, invited_id),
        locked_table="invites",
    )

    assert referrals.invites() == [(referrals.inviter, invited_id, False)]
    assert service.list_pending_referral_inviters() == []
    assert referrals.state() == (10, {}, [])


def test_referral_tracking_attributes_only_unambiguous_main_guild_joins(referrals):
    service = referrals.service
    main_id = service.REFERRAL_GUILD_ID

    def invite(code, uses, inviter):
        return SimpleNamespace(code=code, uses=uses, inviter=SimpleNamespace(id=inviter))

    guild = SimpleNamespace(
        id=main_id,
        invites=AsyncMock(side_effect=[
            [invite("a", 0, referrals.inviter), invite("b", 0, referrals.other_inviter)],
            [invite("a", 1, referrals.inviter), invite("b", 0, referrals.other_inviter)],
            [invite("a", 2, referrals.inviter), invite("b", 1, referrals.other_inviter)],
        ]),
    )
    bot = SimpleNamespace(get_guild=Mock(return_value=guild))

    async def join():
        await service.create_inv_cache(bot)
        await service.handle_member_join(bot, SimpleNamespace(id=92001, guild=SimpleNamespace(id=500), bot=False))
        guild.invites.assert_awaited_once()
        await service.handle_member_join(bot, SimpleNamespace(id=92002, guild=guild, bot=False))
        await service.handle_member_join(bot, SimpleNamespace(id=92003, guild=guild, bot=False))

    asyncio.run(join())

    assert guild.invites.await_count == 3
    assert referrals.invites() == [(referrals.inviter, 92002, False)]
    assert referrals.state() == (10, {}, [])


def test_referral_level_eligibility_is_atomic_when_a_player_jumps_past_five(referrals):
    from models.users_model import Invites, User

    invited_id = 92001
    referrals.service.add_new_invite(referrals.inviter, invited_id)
    with referrals.sessions.begin() as session:
        session.add(User(user_id=invited_id, user_name="Invitee", joined=referrals.now, exp=598, level=4))

    bot, user = referral_bot()
    with referrals.sessions.begin() as session:
        assert referrals.give_exp(session, invited_id, 1) is None
    referrals.run(bot)
    user.send.assert_not_awaited()

    with pytest.raises(RuntimeError, match="Abort EXP grant"):
        with referrals.sessions.begin() as session:
            assert referrals.give_exp(session, invited_id, 2000) == 9
            assert session.get(Invites, (referrals.inviter, invited_id)).rewarded
            raise RuntimeError("Abort EXP grant")

    assert referrals.invites() == [(referrals.inviter, invited_id, False)]
    referrals.run(bot)
    user.send.assert_not_awaited()

    with referrals.sessions.begin() as session:
        assert referrals.give_exp(session, invited_id, 2000) == 9
    assert referrals.invites() == [(referrals.inviter, invited_id, True)]
    card = referrals.view_progress(bot)
    assert next(field for field in card.fields if field.name == "Current Reward Tier").value == "`1`"
    assert referrals.state() == (10, {}, [])

    referrals.run(bot)
    assert referrals.state() == (10, {178: 1}, [1])
    user.send.assert_awaited_once()
    message = user.send.await_args.kwargs
    assert "Invitee" not in str(message["embed"].to_dict())
    assert "Invitee" in message["view"].pages[1].description


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, (10, {}, [])),
        (1, (10, {178: 1}, [1])),
        (3, (310, {178: 1}, [1, 3])),
        (7, (310, {178: 1, 179: 1}, [1, 3, 7])),
    ],
)
def test_automatic_referral_payout_pays_only_unlocked_game_rewards_once(referrals, count, expected):
    from utils.emotes import CHIP_EMOJI

    referrals.qualify(count)
    assert referrals.state() == (10, {}, [])
    bot, user = referral_bot()
    states_at_send = []

    async def send(**kwargs):
        states_at_send.append(referrals.state())

    user.send.side_effect = send
    referrals.run(bot)
    referrals.run(bot)

    assert referrals.state() == expected
    assert states_at_send == ([expected] if count else [])
    bot.get_guild.assert_not_called()
    if count:
        user.send.assert_awaited_once()
        message = user.send.await_args.kwargs
        embed = message["embed"]
        names_page = message["view"].pages[1]
        assert embed.color.value == discord.Color.gold().value
        assert "Sprout 1" not in str(embed.to_dict())
        assert "Sprout 1" in names_page.description
        assert "92001" not in names_page.description
        assert any(field.value == f"**{count}**" for field in embed.fields)
        if count == 1:
            assert embed.fields[0].value == "**1x Iron Box**"
            assert f"**300** {CHIP_EMOJI}" in embed.fields[-1].value
            assert "**2** more" in embed.fields[-1].value
        if count == 7:
            assert embed.fields[0].value.splitlines() == [
                "**1x Iron Box**", f"**300** {CHIP_EMOJI}", "**1x Platinum Box**",
            ]
    else:
        user.send.assert_not_awaited()


def test_concurrent_referrals_qualify_and_pay_each_tier_once(referrals):
    from threading import Barrier

    referrals.qualify(5)
    referrals.seed_invitee(92006)
    referrals.seed_invitee(92007)
    staged = Barrier(2, timeout=5)

    def qualify(invited_id):
        with referrals.sessions.begin() as session:
            assert referrals.give_exp(session, invited_id, 1) == 5
            staged.wait()

    with ThreadPoolExecutor(max_workers=2) as workers:
        for _ in workers.map(qualify, (92006, 92007)):
            pass

    run_contending_operations(
        referrals.engine, referrals.sessions, referrals.award, referrals.award, locked_table="wallet",
    )
    assert referrals.state() == (310, {178: 1, 179: 1}, [1, 3, 7])
    assert len(referrals.deliveries()) == 1
    assert referrals.deliveries()[0].milestones == [1, 3, 7]
    assert referrals.service.list_pending_referral_inviters() == []


@pytest.mark.parametrize(
    ("table", "check"),
    [
        pytest.param("inventory", "item_id <> 179", id="item-grant-fails"),
        pytest.param("referral_reward_claims", "milestone <> 7", id="payout-record-fails"),
    ],
)
def test_referral_payout_failure_rolls_back_rewards_and_queued_delivery(referrals, table, check):
    referrals.qualify(7)
    with referrals.engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT reject_referral_payout CHECK ({check})"))

    with pytest.raises(IntegrityError, match="reject_referral_payout"):
        referrals.award()

    assert referrals.state() == (10, {}, [])
    assert referrals.deliveries() == []
    assert referrals.service.list_pending_referral_inviters() == [referrals.inviter]

    with referrals.engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT reject_referral_payout"))
    bot, user = referral_bot()
    referrals.run(bot)
    assert referrals.state() == (310, {178: 1, 179: 1}, [1, 3, 7])
    user.send.assert_awaited_once()


@pytest.mark.parametrize("failure", ["discord", "delivery-commit"])
def test_referral_dm_retry_after_restart_uses_same_nonce_without_repaying(referrals, failure):
    referrals.qualify(3)
    bot, failed_user = referral_bot()

    def fail_commit(session):
        raise RuntimeError("Injected delivery commit failure")

    async def send_message(**kwargs):
        if failure == "discord":
            raise RuntimeError("Injected Discord send failure")
        event.listen(referrals.sessions, "before_commit", fail_commit, once=True)

    failed_user.send.side_effect = send_message

    referrals.run(bot)
    failed_user.send.assert_awaited_once()
    assert referrals.state() == (310, {178: 1}, [1, 3])
    assert referrals.deliveries()[0].completed_at is None

    new_bot, user = referral_bot()
    referrals.run(new_bot)
    user.send.assert_not_awaited()
    referrals.make_deliveries_due()
    referrals.run(new_bot)
    referrals.run(new_bot)

    user.send.assert_awaited_once()
    assert user.send.await_args.kwargs["nonce"] == failed_user.send.await_args.kwargs["nonce"]
    assert user.send.await_args.kwargs["enforce_nonce"] is True
    assert referrals.deliveries()[0].completed_at is not None
    assert referrals.state() == (310, {178: 1}, [1, 3])


def test_referral_dm_shows_progress_when_no_new_milestone_is_earned(referrals):
    from utils.emotes import CHIP_EMOJI

    referrals.qualify(1)
    bot, user = referral_bot()
    referrals.run(bot)

    referrals.seed_invitee(92002)
    with referrals.sessions.begin() as session:
        assert referrals.give_exp(session, 92002, 1) == 5
    referrals.run(bot)

    assert user.send.await_count == 2
    message = user.send.await_args.kwargs
    latest = message["embed"]
    assert message["view"].pages[1].description == "• Sprout 2"
    assert "**1** more" in latest.fields[-1].value
    assert f"**300** {CHIP_EMOJI}" in latest.fields[-1].value
    assert all("loot" not in field.name for field in latest.fields)
    assert referrals.state() == (10, {178: 1}, [1])


def test_referral_dm_delivery_is_leased_to_one_worker(referrals):
    referrals.qualify(1)
    first_bot, first_user = referral_bot()
    second_bot, second_user = referral_bot()

    async def run():
        sending = asyncio.Event()
        release = asyncio.Event()

        async def hold_send(**kwargs):
            sending.set()
            await release.wait()

        first_user.send.side_effect = hold_send
        first = asyncio.create_task(referrals.worker.process_referrals(first_bot))
        try:
            await asyncio.wait_for(sending.wait(), timeout=5)
            await referrals.worker.process_referrals(second_bot)
        finally:
            release.set()
            await first

    asyncio.run(run())
    first_user.send.assert_awaited_once()
    second_user.send.assert_not_awaited()
    assert referrals.state() == (10, {178: 1}, [1])


@pytest.mark.parametrize("failure", ["discord", "payout-record", "new-role", "create-forbidden"])
def test_referral_role_retry_is_independent_and_notifies_after_delivery(referrals, failure):
    from discord.ext import pages

    referrals.qualify(11)
    role = SimpleNamespace(name="Veyra Early Supporter")
    member = SimpleNamespace(roles=[], add_roles=AsyncMock())
    create_role = failure in {"new-role", "create-forbidden"}
    roles = [] if create_role else [role]
    guild = SimpleNamespace(
        id=referrals.service.REFERRAL_GUILD_ID,
        fetch_roles=AsyncMock(side_effect=lambda: roles.copy()),
        create_role=AsyncMock(),
        fetch_member=AsyncMock(return_value=member),
    )
    bot, user = referral_bot(guild)
    states_before_role = []

    def fail_commit(session):
        raise RuntimeError("Injected role payout record failure")

    async def create_discord_role(**kwargs):
        assert kwargs["name"] == role.name
        assert kwargs["permissions"].value == 0
        assert kwargs["hoist"] is kwargs["mentionable"] is False
        if failure == "create-forbidden" and guild.create_role.await_count == 1:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Missing Manage Roles")
        roles.append(role)
        return role

    async def grant_role(*args, **kwargs):
        states_before_role.append(referrals.state())
        if failure in {"discord", "new-role"} and len(states_before_role) == 1:
            raise RuntimeError("Injected Discord role failure")
        member.roles.append(role)
        if failure == "payout-record":
            event.listen(referrals.sessions, "before_commit", fail_commit, once=True)

    guild.create_role.side_effect = create_discord_role
    member.add_roles.side_effect = grant_role

    referrals.run(bot)
    game_rewards = (310, {178: 1, 179: 1}, [1, 3, 7])
    assert referrals.state() == game_rewards
    user.send.assert_awaited_once()
    first = user.send.await_args.kwargs
    assert "Last tier unlocked" in first["embed"].fields[-1].value
    assert isinstance(first["view"], pages.Paginator)
    assert len(first["view"].pages) == 3
    assert first["view"].user is user
    assert "Sprout 1" not in str(first["embed"].to_dict())
    assert "Sprout 1" in first["view"].pages[1].description
    assert first["view"].pages[2].description == "• Sprout 11"
    asyncio.run(first["view"].goto_page(2))
    first["view"].message.edit.assert_awaited_once()

    referrals.make_deliveries_due()
    restarted_bot, restarted_user = referral_bot(guild)
    referrals.run(restarted_bot)
    assert referrals.state() == (310, {178: 1, 179: 1}, [1, 3, 7, 11])
    assert member.roles == [role]
    assert states_before_role == [game_rewards] * (2 if failure in {"discord", "new-role"} else 1)
    assert roles == [role]
    assert guild.create_role.await_count == {"new-role": 1, "create-forbidden": 2}.get(failure, 0)
    assert all(call.kwargs["atomic"] is True for call in member.add_roles.await_args_list)
    assert all(call.args == (referrals.service.REFERRAL_GUILD_ID,) for call in bot.get_guild.call_args_list)
    assert all(call.args == (referrals.service.REFERRAL_GUILD_ID,) for call in restarted_bot.get_guild.call_args_list)

    referrals.run(restarted_bot)
    referrals.run(restarted_bot)
    restarted_user.send.assert_awaited_once()
    role_dm = restarted_user.send.await_args.kwargs
    assert "maxing out" in role_dm["embed"].title
    assert role_dm["embed"].fields[0].value == "**Veyra Early Supporter**"
    assert role_dm["nonce"] != first["nonce"]


def test_concurrent_referral_role_deliveries_create_one_role(referrals):
    async def run():
        creating = asyncio.Event()
        finish_creation = asyncio.Event()
        roles = []
        role = SimpleNamespace(name="Veyra Early Supporter")
        guild_id = referrals.service.REFERRAL_GUILD_ID
        first = SimpleNamespace(roles=[], add_roles=AsyncMock())
        second = SimpleNamespace(roles=[], add_roles=AsyncMock())

        async def create_role(**kwargs):
            creating.set()
            await finish_creation.wait()
            roles.append(role)
            return role

        first_guild = SimpleNamespace(
            id=guild_id, fetch_roles=AsyncMock(return_value=[]),
            create_role=AsyncMock(side_effect=create_role), fetch_member=AsyncMock(return_value=first),
        )
        second_guild = SimpleNamespace(
            id=guild_id, fetch_roles=AsyncMock(side_effect=lambda: roles.copy()),
            create_role=AsyncMock(), fetch_member=AsyncMock(return_value=second),
        )
        first_bot, _ = referral_bot(first_guild)
        second_bot, _ = referral_bot(second_guild)
        first_delivery = SimpleNamespace(user_id=referrals.inviter, role_milestone=11)
        second_delivery = SimpleNamespace(user_id=referrals.other_inviter, role_milestone=11)
        first_attempt = asyncio.create_task(referrals.worker._deliver_role(first_bot, first_delivery))
        try:
            await asyncio.wait_for(creating.wait(), timeout=5)
            with pytest.raises(RuntimeError, match="Another worker"):
                await referrals.worker._deliver_role(second_bot, second_delivery)
        finally:
            finish_creation.set()
            await first_attempt

        await referrals.worker._deliver_role(second_bot, second_delivery)
        assert roles == [role]
        first_guild.create_role.assert_awaited_once()
        second_guild.create_role.assert_not_awaited()
        assert first.add_roles.await_args.args == second.add_roles.await_args.args == (role,)

    asyncio.run(run())


@pytest.mark.parametrize("notifications_enabled", [True, False], ids=["closed-dms", "opted-out"])
def test_referral_role_is_paid_even_when_the_dm_cannot_be_sent(referrals, notifications_enabled):
    from models.users_model import User

    referrals.qualify(11)
    with referrals.sessions.begin() as session:
        session.get(User, referrals.inviter).notif = notifications_enabled
    role = SimpleNamespace(name="Veyra Early Supporter")
    member = SimpleNamespace(roles=[], add_roles=AsyncMock())
    guild = SimpleNamespace(
        id=referrals.service.REFERRAL_GUILD_ID, fetch_roles=AsyncMock(return_value=[role]),
        fetch_member=AsyncMock(return_value=member),
    )
    bot, user = referral_bot(guild)
    user.send.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "DMs closed")

    referrals.run(bot)
    referrals.run(bot)
    referrals.make_deliveries_due()
    referrals.run(bot)

    assert referrals.state() == (310, {178: 1, 179: 1}, [1, 3, 7, 11])
    member.add_roles.assert_awaited_once()
    assert user.send.await_count == (2 if notifications_enabled else 0)
    assert all(delivery.completed_at is not None for delivery in referrals.deliveries())


def test_referral_migration_catches_up_existing_qualified_referrals(database, monkeypatch):
    from database.seed import seed_core_data
    from models.users_model import User, Wallet

    engine, directory = database
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0006")

    sessions = sessionmaker(bind=engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with sessions.begin() as session:
        session.add_all([
            User(user_id=91001, user_name="Inviter", joined=now),
            User(user_id=92001, user_name="Skipped level 5", joined=now, exp=2100, level=8),
            User(user_id=92002, user_name="Below level 5", joined=now, exp=599, level=4),
            User(user_id=92003, user_name="Registered before invite", joined=now, exp=2100, level=8),
            User(user_id=92004, user_name="Already qualified", joined=now, exp=600, level=5),
        ])
        session.flush()
        session.execute(Wallet.__table__.insert().values(user_id=91001, gold=50, chip=10))
        session.execute(text("""
            INSERT INTO invites (inviter_id, invited_id, created_at, rewarded)
            VALUES (91001, :invited_id, :created_at, :rewarded)
        """), [
            {"invited_id": 92001, "created_at": now - timedelta(days=1), "rewarded": False},
            {"invited_id": 92002, "created_at": now - timedelta(days=1), "rewarded": False},
            {"invited_id": 92003, "created_at": now + timedelta(days=1), "rewarded": False},
            {"invited_id": 92004, "created_at": now - timedelta(days=1), "rewarded": True},
        ])

    migrate.upgrade_database(engine)
    archive, = directory.glob("veyra-pre-migration-*.dump")
    migrate.upgrade_database(engine)
    assert list(directory.glob("*.dump")) == [archive]
    assert values(engine, "SELECT rewarded FROM invites ORDER BY invited_id") == [True, False, False, True]
    assert values(engine, "SELECT chip FROM wallet") == [10]
    assert values(engine, "SELECT milestone FROM referral_reward_claims") == []
    assert values(engine, "SELECT item_id FROM inventory") == []
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.check(config)

    # Startup seeds the reward catalog before starting the referral job.
    seed_core_data(engine)
    isolate_service_imports(monkeypatch)
    from services import referral_notifications, refferal_services

    for module in (referral_notifications, refferal_services):
        monkeypatch.setattr(module, "Session", sessions)
    bot, user = referral_bot()
    asyncio.run(referral_notifications.process_referrals(bot))
    asyncio.run(referral_notifications.process_referrals(bot))

    assert values(engine, "SELECT milestone FROM referral_reward_claims") == [1]
    assert values(engine, "SELECT item_id FROM inventory") == [178]
    assert values(engine, "SELECT chip FROM wallet") == [10]
    user.send.assert_awaited_once()
    names = user.send.await_args.kwargs["view"].pages[1].description
    assert "Skipped level 5" in names and "Already qualified" in names
    assert "Registered before invite" not in names and "Below level 5" not in names


@pytest.fixture
def lottery(database, monkeypatch):
    from models.users_model import User, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import economy_services, game_events_services, lottery_services, users_services
    from utils.embeds.lottery import sendlottery

    for module in (economy_services, game_events_services, lottery_services, users_services):
        monkeypatch.setattr(module, "Session", sessions)
    monkeypatch.setattr(sendlottery, "last_lottery_messages", {})
    clock = SimpleNamespace(now=datetime(2026, 12, 11, 23, 59, tzinfo=timezone.utc))
    monkeypatch.setattr(lottery_services, "_database_now", lambda _session: clock.now)

    player, other_player = 91001, 91002
    with sessions.begin() as session:
        for user_id in (player, other_player):
            user = User(user_id=user_id, user_name=f"Player {user_id}", joined=clock.now.replace(tzinfo=None))
            user.wallet = Wallet(gold=100)
            session.add(user)

    return SimpleNamespace(
        engine=engine, sessions=sessions, clock=clock, service=lottery_services,
        sender=sendlottery, player=player, other_player=other_player,
    )


def test_lottery_failed_ticket_insert_rolls_back_the_debit(lottery):
    round_id, price = lottery.service.get_or_open_lottery_round()
    assert price == 10
    with lottery.engine.begin() as connection:
        connection.execute(text("ALTER TABLE lottery_entries ADD CONSTRAINT test_ticket_insert_failure CHECK (false)"))

    with pytest.raises(IntegrityError, match="test_ticket_insert_failure"):
        lottery.service.create_ticket(lottery.player, round_id)

    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 100]
    assert lottery.service.get_lottery_stats(round_id) == (0, 0)


@pytest.mark.parametrize("purchase_first", [True, False], ids=["purchase-first", "closure-first"])
def test_lottery_purchase_and_closure_use_the_same_round_lock(lottery, purchase_first):
    round_id, price = lottery.service.get_or_open_lottery_round()

    def purchase():
        try:
            return lottery.service.create_ticket(lottery.player, round_id)
        except lottery.service.LotteryRoundClosedError:
            return None

    def close():
        # This operation starts either before purchase or once purchase holds the row lock.
        lottery.clock.now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        return lottery.service.close_due_lottery_round()

    operations = (purchase, close) if purchase_first else (close, purchase)
    first, second = run_contending_operations(
        lottery.engine, lottery.sessions, *operations, locked_table="lottery_rounds",
    )
    ticket, closed_round = (first, second) if purchase_first else (second, first)
    assert closed_round == round_id
    assert values(lottery.engine, "SELECT status FROM lottery_rounds") == ["closed"]
    if purchase_first:
        assert 1_000_000 <= ticket <= 9_999_999
        assert lottery.service.get_lottery_result(round_id) == (lottery.player, ticket, price, {lottery.player: 1})
        assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [90, 100]
    else:
        assert ticket is None
        assert lottery.service.get_lottery_result(round_id) is None
        assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 100]


def lottery_discord(sender):
    async def no_channel_history(**_kwargs):
        for message in ():
            yield message

    channels, guilds = [], {}
    for message_id, target in enumerate(sender.LOTTERY_TARGETS, start=50000):
        channel_id = target["channel_id"]
        channel = SimpleNamespace(
            history=no_channel_history,
            send=AsyncMock(return_value=SimpleNamespace(id=message_id, delete=AsyncMock())),
        )
        channels.append(channel)
        guilds[target["guild_id"]] = SimpleNamespace(get_channel=Mock(side_effect={channel_id: channel}.get))
    return SimpleNamespace(user=SimpleNamespace(id=1), get_guild=Mock(side_effect=guilds.get)), channels


def test_lottery_buttons_use_the_shared_round_price_and_reject_stale_purchases(lottery):
    bot, channels = lottery_discord(lottery.sender)

    async def click(view):
        response = SimpleNamespace(send_message=AsyncMock())
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=lottery.player, mention=f"<@{lottery.player}>"),
            response=response,
        )
        await view.children[0].callback(interaction)
        response.send_message.assert_awaited_once()
        return response.send_message.await_args.args[0]

    async def exercise():
        await lottery.sender.send_lottery(bot)
        old_views = [channel.send.await_args.kwargs["view"] for channel in channels]
        friday_round, friday_price = lottery.service.get_or_open_lottery_round()
        assert friday_price == 10
        assert [view.round_id for view in old_views] == [friday_round] * 2
        assert [view.children[0].label for view in old_views] == ["🎟️ Buy Ticket 10"] * 2
        assert "You bought a ticket" in await click(old_views[0])

        lottery.clock.now = datetime(2026, 12, 12, tzinfo=timezone.utc)
        # The previous day's button must reject purchases even before settlement marks it closed.
        assert "closed" in (await click(old_views[1])).lower()
        assert lottery.service.get_lottery_stats(friday_round) == (1, 10)

        await lottery.sender.send_lottery(bot)
        views = [channel.send.await_args.kwargs["view"] for channel in channels]
        saturday_round, saturday_price = lottery.service.get_or_open_lottery_round()
        assert saturday_round != friday_round
        assert saturday_price == 50
        assert [view.round_id for view in views] == [saturday_round] * 2
        assert [view.children[0].label for view in views] == ["🎟️ Buy Ticket 50"] * 2
        assert "You bought a ticket" in await click(views[1])
        assert lottery.service.get_lottery_stats(saturday_round) == (1, 50)
        assert lottery.service.create_ticket(lottery.player, saturday_round) == 0

    asyncio.run(exercise())
    assert values(lottery.engine, "SELECT ticket_price FROM lottery_rounds ORDER BY cutoff") == [10, 50]
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [40, 100]


def test_lottery_result_and_cleanup_ignore_the_next_round(lottery):
    old_round, _ = lottery.service.get_or_open_lottery_round()
    winning_ticket = lottery.service.create_ticket(lottery.player, old_round)
    lottery.clock.now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    next_round, next_price = lottery.service.get_or_open_lottery_round()
    lottery.service.create_ticket(lottery.other_player, next_round)

    bot, channels = lottery_discord(lottery.sender)

    async def buy_during_result_post(**_kwargs):
        # A ticket bought while Discord is posting the result belongs to the next round.
        assert lottery.service.create_ticket(lottery.other_player, next_round)
        return channels[0].send.return_value

    channels[0].send.side_effect = buy_during_result_post
    asyncio.run(lottery.sender.send_result(bot))

    for channel in channels:
        result = channel.send.await_args.kwargs
        assert f"<@{lottery.player}>" in result["content"]
        assert str(winning_ticket) in result["embed"].description
    assert lottery.service.get_lottery_stats(old_round) == (0, 0)
    assert lottery.service.get_lottery_stats(next_round) == (2, 2 * next_price)
    assert values(lottery.engine, "SELECT status FROM lottery_rounds ORDER BY cutoff") == ["settled", "open"]
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 0]
    assert values(lottery.engine, "SELECT event_type FROM game_events") == ["lottery_win"]


def test_lottery_migration_preserves_legacy_tickets_and_prize_pool(database, monkeypatch):
    from models.users_model import LotteryRound

    engine, _ = database
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0002")
        connection.execute(text(
            "INSERT INTO lottery_entries (user_id, tickets, ticket_price) "
            "VALUES (91001, '[1234567, 1234568]', 10), (91002, '[1234569]', 50)"
        ))
        command.upgrade(config, "0003")
        round_id, status = connection.execute(text("SELECT id, status FROM lottery_rounds")).one()
        assert status == "closed"

    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import lottery_services

    monkeypatch.setattr(lottery_services, "Session", sessions)

    assert lottery_services.get_user_tickets(91001, round_id) == [1234567, 1234568]
    assert lottery_services.get_user_tickets(91002, round_id) == [1234569]
    assert lottery_services.get_lottery_stats(round_id) == (3, 70)
    _, _, prize_pool, participants = lottery_services.get_lottery_result(round_id)
    assert (prize_pool, participants) == (70, {91001: 2, 91002: 1})

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    with sessions() as session:
        assert session.get(LotteryRound, round_id).status == "needs_review"
    assert lottery_services.get_lottery_stats(round_id) == (3, 70)
    assert lottery_services.close_due_lottery_round() is None
    assert lottery_services.settle_lottery_round(round_id, []) is False
    assert lottery_services.read_settled_lottery_result(round_id) is None


def lottery_round_ready_to_settle(lottery, *players):
    round_id, _ = lottery.service.get_or_open_lottery_round()
    ticket_ids = [lottery.service.create_ticket(player, round_id) for player in players]
    assert all(ticket_ids)
    lottery.clock.now += timedelta(minutes=1)
    assert lottery.service.close_due_lottery_round() == round_id
    return round_id, ticket_ids


def lottery_announcement_ids(lottery, round_id):
    from models.users_model import LotteryAnnouncement

    with lottery.sessions() as session:
        return dict(session.execute(
            select(LotteryAnnouncement.guild_id, LotteryAnnouncement.message_id)
            .where(LotteryAnnouncement.round_id == round_id)
        ).all())


def test_lottery_concurrent_settlement_persists_one_outcome_and_payout(lottery, monkeypatch):
    round_id, [ticket] = lottery_round_ready_to_settle(lottery, lottery.player)

    def settle():
        return lottery.service.settle_lottery_round(round_id, lottery.sender.LOTTERY_TARGETS)

    first, second = run_contending_operations(
        lottery.engine, lottery.sessions, settle, settle, locked_table="lottery_rounds",
    )

    assert first is True
    assert second is False
    assert lottery.service.read_settled_lottery_result(round_id) == (lottery.player, ticket, 10)
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 100]
    assert values(lottery.engine, "SELECT biggest_lottery_win FROM user_stats") == [10]
    assert values(lottery.engine, "SELECT event_type FROM game_events") == ["lottery_win"]
    assert lottery_announcement_ids(lottery, round_id) == {
        target["guild_id"]: None for target in lottery.sender.LOTTERY_TARGETS
    }

    redraw = Mock(side_effect=AssertionError("A paid round cannot be redrawn"))
    monkeypatch.setattr(lottery.service.random, "choice", redraw)
    assert settle() is False
    redraw.assert_not_called()
    assert lottery.service.read_settled_lottery_result(round_id) == (lottery.player, ticket, 10)
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 100]


def test_lottery_settlement_rolls_back_payout_if_announcement_insert_fails(lottery, monkeypatch):
    round_id, [winning_ticket, losing_ticket] = lottery_round_ready_to_settle(
        lottery, lottery.player, lottery.other_player,
    )
    draw = Mock(return_value=(lottery.player, winning_ticket))
    monkeypatch.setattr(lottery.service.random, "choice", draw)
    with lottery.engine.begin() as connection:
        connection.execute(text(
            "ALTER TABLE lottery_announcements "
            "ADD CONSTRAINT test_announcement_insert_failure CHECK (false)"
        ))

    with pytest.raises(IntegrityError, match="test_announcement_insert_failure"):
        lottery.service.settle_lottery_round(round_id, lottery.sender.LOTTERY_TARGETS)

    draw.assert_called_once()
    assert set(draw.call_args.args[0]) == {
        (lottery.player, winning_ticket), (lottery.other_player, losing_ticket),
    }
    assert lottery.service.read_settled_lottery_result(round_id) is None
    assert values(lottery.engine, "SELECT status FROM lottery_rounds") == ["closed"]
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [90, 90]
    assert values(lottery.engine, "SELECT event_type FROM game_events") == []
    assert values(lottery.engine, "SELECT biggest_lottery_win FROM user_stats") == []
    assert lottery_announcement_ids(lottery, round_id) == {}
    assert lottery.service.get_lottery_stats(round_id) == (2, 20)

    with lottery.engine.begin() as connection:
        connection.execute(text(
            "ALTER TABLE lottery_announcements DROP CONSTRAINT test_announcement_insert_failure"
        ))

    assert lottery.service.settle_lottery_round(round_id, lottery.sender.LOTTERY_TARGETS) is True
    assert lottery.service.read_settled_lottery_result(round_id) == (lottery.player, winning_ticket, 20)
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [110, 90]
    assert values(lottery.engine, "SELECT biggest_lottery_win FROM user_stats") == [20]
    assert values(lottery.engine, "SELECT event_type FROM game_events ORDER BY user_id") == [
        "lottery_win", "lottery_loss",
    ]
    assert lottery.service.get_lottery_stats(round_id) == (0, 0)


def test_lottery_announcement_failure_retries_only_that_guild_after_restart(lottery):
    round_id, [ticket] = lottery_round_ready_to_settle(lottery, lottery.player)
    failed_target, delivered_target = lottery.sender.LOTTERY_TARGETS
    bot, [failed_channel, delivered_channel] = lottery_discord(lottery.sender)
    failed_channel.send.side_effect = RuntimeError("Injected Discord send failure")

    asyncio.run(lottery.sender.send_result(bot))

    failed_channel.send.assert_awaited_once()
    delivered_channel.send.assert_awaited_once()
    assert lottery.service.read_settled_lottery_result(round_id) == (lottery.player, ticket, 10)
    assert lottery_announcement_ids(lottery, round_id) == {
        failed_target["guild_id"]: None,
        delivered_target["guild_id"]: delivered_channel.send.return_value.id,
    }

    lottery.clock.now += timedelta(minutes=3)
    restarted_bot, [failed_channel, delivered_channel] = lottery_discord(lottery.sender)
    failed_channel.send.return_value.id = 50001
    asyncio.run(lottery.sender.send_result(restarted_bot))

    failed_channel.send.assert_awaited_once()
    delivered_channel.send.assert_not_awaited()
    assert str(ticket) in failed_channel.send.await_args.kwargs["embed"].description
    assert lottery_announcement_ids(lottery, round_id)[failed_target["guild_id"]] == 50001
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 100]
    assert values(lottery.engine, "SELECT event_type FROM game_events") == ["lottery_win"]


def test_lottery_announcement_recovers_existing_discord_post_if_recording_delivery_fails(lottery, monkeypatch):
    round_id, [ticket] = lottery_round_ready_to_settle(lottery, lottery.player)
    interrupted_target = lottery.sender.LOTTERY_TARGETS[0]
    bot, channels = lottery_discord(lottery.sender)
    posted_messages = []

    async def send_and_keep_history(**kwargs):
        message = SimpleNamespace(
            id=50002, author=bot.user, content=kwargs["content"],
            embeds=[kwargs["embed"]], delete=AsyncMock(),
        )
        posted_messages.append(message)
        return message

    channels[0].send.side_effect = send_and_keep_history
    acknowledge = lottery.sender.mark_lottery_announcement_delivered

    def fail_recording(round_id, guild_id, *args, **kwargs):
        if guild_id == interrupted_target["guild_id"]:
            raise RuntimeError("Interrupted after sending the Discord notification")
        return acknowledge(round_id, guild_id, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(lottery.sender, "mark_lottery_announcement_delivered", fail_recording)
        # A crashed worker cannot release its lease.
        patch.setattr(lottery.sender, "release_lottery_announcement", Mock())
        asyncio.run(lottery.sender.send_result(bot))
    assert len(posted_messages) == 1
    assert lottery_announcement_ids(lottery, round_id)[interrupted_target["guild_id"]] is None

    restarted_bot, restarted_channels = lottery_discord(lottery.sender)
    asyncio.run(lottery.sender.send_result(restarted_bot))
    restarted_channels[0].send.assert_not_awaited()
    assert lottery_announcement_ids(lottery, round_id)[interrupted_target["guild_id"]] is None

    lottery.clock.now += timedelta(minutes=3)

    async def history(**_kwargs):
        for message in posted_messages:
            yield message

    restarted_channels[0].history = history
    asyncio.run(lottery.sender.send_result(restarted_bot))

    for channel in restarted_channels:
        channel.send.assert_not_awaited()
    posted_messages[0].delete.assert_not_awaited()
    assert lottery_announcement_ids(lottery, round_id)[interrupted_target["guild_id"]] == 50002
    assert lottery.service.read_settled_lottery_result(round_id) == (lottery.player, ticket, 10)
    assert values(lottery.engine, "SELECT event_type FROM game_events") == ["lottery_win"]


def test_lottery_empty_round_persists_zero_prize_and_announces_once(lottery):
    round_id, [] = lottery_round_ready_to_settle(lottery)
    bot, channels = lottery_discord(lottery.sender)

    asyncio.run(lottery.sender.send_result(bot))
    asyncio.run(lottery.sender.send_result(bot))

    assert lottery.service.read_settled_lottery_result(round_id) == (None, None, 0)
    assert values(lottery.engine, "SELECT status FROM lottery_rounds") == ["settled"]
    assert values(lottery.engine, "SELECT gold FROM wallet ORDER BY user_id") == [100, 100]
    assert values(lottery.engine, "SELECT event_type FROM game_events") == []
    for channel in channels:
        channel.send.assert_awaited_once()
        assert "No one bought tickets today." in channel.send.await_args.kwargs["content"]


@pytest.fixture
def weekly_leaderboard(database, monkeypatch):
    from models.users_model import User, UserStats, Wallet, WeeklyLeaderboardResult

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)

    from services import economy_services, leaderboard_services, users_services
    from utils.embeds.leaderboard import weeklyleaderboard

    for module in (economy_services, leaderboard_services, users_services):
        monkeypatch.setattr(module, "Session", sessions)

    players = (91001, 91002, 91003, 91004)
    starting_gold = (500, 250, 100, 25)
    with sessions.begin() as session:
        migration_week = session.scalar(select(WeeklyLeaderboardResult.week_start))
        for user_id, gold, wins in zip(players, starting_gold, (7, 0, 0, 0)):
            user = User(user_id=user_id, user_name=f"Player {user_id}", joined=datetime(2040, 1, 1))
            user.wallet = Wallet(gold=gold)
            user.user_stats = UserStats(weekly_rank1_count=wins)
            session.add(user)

    week_start = migration_week + timedelta(days=7)
    clock = SimpleNamespace(day=week_start)
    monkeypatch.setattr(leaderboard_services, "today", lambda: clock.day)

    def result(week=week_start):
        with sessions() as session:
            return session.get(WeeklyLeaderboardResult, week)

    return SimpleNamespace(
        engine=engine, sessions=sessions, service=leaderboard_services, sender=weeklyleaderboard,
        players=players, week=week_start, clock=clock, result=result,
        wins=lambda: values(engine, "SELECT weekly_rank1_count FROM user_stats ORDER BY user_id"),
        snapshot=[{"user_id": user_id, "gold": gold} for user_id, gold in zip(players[:3], starting_gold)],
    )


def weekly_leaderboard_discord(message_id=50001):
    channel = SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(id=message_id)))
    guild = SimpleNamespace(get_channel=Mock(return_value=channel))
    bot = SimpleNamespace(
        get_guild=Mock(return_value=guild),
        fetch_user=AsyncMock(side_effect=lambda user_id: SimpleNamespace(name=f"Player {user_id}")),
    )
    return bot, channel


def test_weekly_leaderboard_concurrent_record_awards_first_place_once(weekly_leaderboard):
    leaderboard = weekly_leaderboard
    record = leaderboard.service.record_weekly_leaderboard
    assert run_contending_operations(
        leaderboard.engine, leaderboard.sessions, record, record, locked_table="weekly_leaderboard_results",
    ) == (True, False)

    assert leaderboard.result().standings == leaderboard.snapshot
    assert leaderboard.service.list_pending_leaderboard_weeks() == [leaderboard.week]
    assert leaderboard.wins() == [8, 0, 0, 0]
    assert not record()


def test_weekly_leaderboard_commit_failure_rolls_back_result_and_counter(weekly_leaderboard):
    from models.users_model import UserStats, WeeklyLeaderboardResult

    leaderboard = weekly_leaderboard

    def fail_commit(session):
        assert session.get(WeeklyLeaderboardResult, leaderboard.week).standings == leaderboard.snapshot
        assert session.get(UserStats, leaderboard.players[0]).weekly_rank1_count == 8
        raise RuntimeError("Injected leaderboard commit failure")

    event.listen(leaderboard.sessions, "before_commit", fail_commit, once=True)
    with pytest.raises(RuntimeError, match="Injected leaderboard commit failure"):
        leaderboard.service.record_weekly_leaderboard()

    assert leaderboard.result() is None
    assert leaderboard.wins() == [7, 0, 0, 0]
    assert leaderboard.service.record_weekly_leaderboard()
    assert leaderboard.wins() == [8, 0, 0, 0]


def test_weekly_leaderboard_retries_saved_standings_after_discord_failure(weekly_leaderboard, caplog):
    from models.users_model import Wallet

    leaderboard = weekly_leaderboard
    bot, channel = weekly_leaderboard_discord()

    async def fail_send(**kwargs):
        assert leaderboard.result().standings == leaderboard.snapshot
        assert leaderboard.wins() == [8, 0, 0, 0]
        raise RuntimeError("Injected weekly leaderboard send failure")

    channel.send.side_effect = fail_send
    asyncio.run(leaderboard.sender.send_weekly_leaderboard(bot))
    channel.send.assert_awaited_once()
    assert "Failed to send the weekly leaderboard" in caplog.text
    assert leaderboard.result().message_id is None
    assert leaderboard.result().lease_until is None
    attempted_post = channel.send.await_args.kwargs

    # Change the rankings before the bot restarts and retries the saved week.
    with leaderboard.sessions.begin() as session:
        session.get(Wallet, leaderboard.players[-1]).gold = 1000
    leaderboard.clock.day += timedelta(days=2)
    restarted_bot, retry_channel = weekly_leaderboard_discord(message_id=50002)
    asyncio.run(leaderboard.sender.send_weekly_leaderboard(restarted_bot))
    asyncio.run(leaderboard.sender.send_weekly_leaderboard(restarted_bot))

    retry_channel.send.assert_awaited_once()
    retry = retry_channel.send.await_args.kwargs
    assert retry["content"] == attempted_post["content"] == "Hi everyone 👑 Weekly Leaderboard Drop!"
    assert retry["embed"].to_dict() == attempted_post["embed"].to_dict()
    assert retry["embed"].fields[0].name == f"🥇 #1 — Player {leaderboard.players[0]}"
    assert retry["nonce"] == attempted_post["nonce"]
    assert retry["enforce_nonce"] is True
    assert leaderboard.result().standings == leaderboard.snapshot
    assert leaderboard.result().message_id == 50002
    assert leaderboard.wins() == [8, 0, 0, 0]

    leaderboard.clock.day = leaderboard.week + timedelta(days=7)
    assert leaderboard.service.record_weekly_leaderboard()
    assert leaderboard.result(leaderboard.clock.day).standings[0] == {
        "user_id": leaderboard.players[-1], "gold": 1000,
    }
    assert leaderboard.wins() == [8, 0, 0, 1]


def test_weekly_leaderboard_concurrent_workers_send_one_post(weekly_leaderboard):
    leaderboard = weekly_leaderboard
    bot, channel = weekly_leaderboard_discord()

    async def run():
        sending = asyncio.Event()
        release = asyncio.Event()

        async def hold_send(**kwargs):
            sending.set()
            await release.wait()
            return SimpleNamespace(id=50001)

        channel.send.side_effect = hold_send
        first_attempt = asyncio.create_task(leaderboard.sender.send_weekly_leaderboard(bot))
        try:
            await asyncio.wait_for(sending.wait(), timeout=5)
            await leaderboard.sender.send_weekly_leaderboard(bot)
        finally:
            release.set()
            await first_attempt

    asyncio.run(run())
    channel.send.assert_awaited_once()
    assert leaderboard.result().message_id == 50001
    assert leaderboard.wins() == [8, 0, 0, 0]


def test_weekly_leaderboard_restart_retries_an_expired_delivery_lease(weekly_leaderboard):
    leaderboard = weekly_leaderboard
    assert leaderboard.service.record_weekly_leaderboard()
    assert leaderboard.service.claim_weekly_leaderboard_announcement(leaderboard.week) is not None
    bot, channel = weekly_leaderboard_discord()

    asyncio.run(leaderboard.sender.send_weekly_leaderboard(bot))
    channel.send.assert_not_awaited()

    with leaderboard.engine.begin() as connection:
        connection.execute(text("""
            UPDATE weekly_leaderboard_results
            SET lease_until = now() - interval '1 second' WHERE week_start = :week
        """), {"week": leaderboard.week})

    asyncio.run(leaderboard.sender.send_weekly_leaderboard(bot))
    channel.send.assert_awaited_once()
    assert leaderboard.result().message_id == 50001
    assert leaderboard.result().lease_until is None
    assert leaderboard.wins() == [8, 0, 0, 0]


def test_weekly_leaderboard_records_empty_week_without_awarding_wins(weekly_leaderboard):
    leaderboard = weekly_leaderboard
    with leaderboard.engine.begin() as connection:
        connection.execute(text("DELETE FROM wallet"))
    bot, channel = weekly_leaderboard_discord()

    asyncio.run(leaderboard.sender.send_weekly_leaderboard(bot))
    asyncio.run(leaderboard.sender.send_weekly_leaderboard(bot))

    channel.send.assert_awaited_once()
    assert leaderboard.result().standings == []
    assert leaderboard.result().message_id == 50001
    assert leaderboard.wins() == [7, 0, 0, 0]


def test_weekly_leaderboard_migration_preserves_stats_and_skips_the_cutover_week(database, monkeypatch):
    from models.users_model import User, UserStats, Wallet, WeeklyLeaderboardResult

    engine, directory = database
    config = Config(str(ROOT / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0005")

    sessions = sessionmaker(bind=engine)
    with sessions.begin() as session:
        session.add(User(
            user_id=91001, user_name="Existing Leader", joined=datetime(2040, 1, 1),
            user_stats=UserStats(weekly_rank1_count=7),
        ))
        session.flush()
        session.execute(Wallet.__table__.insert().values(user_id=91001, gold=500, chip=0))

    migrate.upgrade_database(engine)
    assert values(engine, "SELECT version_num FROM alembic_version") == [APP_REVISION]
    archive, = directory.glob("veyra-pre-migration-*.dump")
    migrate.upgrade_database(engine)
    assert list(directory.glob("veyra-pre-migration-*.dump")) == [archive]
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.check(config)

    isolate_service_imports(monkeypatch)
    from services import leaderboard_services

    monkeypatch.setattr(leaderboard_services, "Session", sessions)
    with sessions() as session:
        migration_week = session.scalars(select(WeeklyLeaderboardResult)).one()
        assert migration_week.week_start.weekday() == 6
        assert migration_week.standings is None
        monkeypatch.setattr(leaderboard_services, "today", lambda: migration_week.week_start + timedelta(days=6))

    assert not leaderboard_services.record_weekly_leaderboard()
    assert leaderboard_services.list_pending_leaderboard_weeks() == []
    assert values(engine, "SELECT weekly_rank1_count FROM user_stats") == [7]


@pytest.fixture
def robbery(database, monkeypatch):
    from models.users_model import User, UserEffects, UserQuest, Wallet

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import jobs_services as jobs

    monkeypatch.setattr(jobs, "Session", sessions)
    roll = SimpleNamespace(random=lambda: 0.1, uniform=lambda *_: 0.08)
    monkeypatch.setattr(jobs, "random", roll)
    now = datetime.utcnow()
    with sessions.begin() as session:
        for uid, amount in [(101, 100), (102, 100), (103, 1_000)]:
            session.add(User(
                user_id=uid, user_name=str(uid), joined=now, energy=150, wallet=Wallet(gold=amount),
                quests=[UserQuest(user_id=uid, quest_id="hard_worker", target=5,
                                  expires_at=now + timedelta(days=1))],
            ))

    def attempt(uid=101, target=103):
        return jobs.JobsClass(uid).thief(SimpleNamespace(id=target))

    def effect(name="LUCK OF THE ABYSS", expiry=now + timedelta(hours=24)):
        with sessions.begin() as session:
            session.add(UserEffects(user_id=101, effect_name=name, strain=32, expire_at=expiry))

    return SimpleNamespace(
        engine=engine, sessions=sessions, jobs=jobs, roll=roll, attempt=attempt, effect=effect,
        wallets=lambda: values(engine, "SELECT gold FROM wallet ORDER BY user_id"),
        energy=lambda: values(engine, "SELECT energy FROM users ORDER BY user_id"),
        progress=lambda: values(engine, "SELECT progress FROM quests ORDER BY user_id"),
        shields=lambda: values(engine, "SELECT user_id FROM wallet WHERE robbery_shield_until > now()"),
        active=lambda: values(engine, "SELECT effect_name FROM user_effects WHERE expire_at > now() AT TIME ZONE 'UTC'"),
    )


@pytest.mark.parametrize("wealth,credit,loss", [(100, 8, 1), (1_099, 87, 10), (99_999, 300, 999),
                                               (100_000, 300, 1_000), (1_000_000, 300, 1_000)])
def test_thief_commits_separate_reward_and_victim_loss(robbery, wealth, credit, loss):
    with robbery.engine.begin() as conn:
        conn.execute(text("UPDATE wallet SET gold = :gold WHERE user_id = 103"), {"gold": wealth})
    response = robbery.attempt()
    assert str(credit) in response and f"**{loss}G**" in response
    assert robbery.wallets() == [100 + credit, 100, wealth - loss]
    assert robbery.energy() == [81, 150, 150]
    assert robbery.progress() == [1, 0, 0]
    assert robbery.shields() == [103]


def test_thief_shield_serializes_robbers_and_survives_restart(robbery, monkeypatch):
    _, blocked = run_contending_operations(
        robbery.engine, robbery.sessions, robbery.attempt, lambda: robbery.attempt(102), locked_table="wallet",
    )
    assert "security for another" in blocked
    monkeypatch.setattr(robbery.jobs, "Session", sessionmaker(bind=robbery.engine))
    assert "security for another" in robbery.attempt(102)
    assert robbery.wallets() == [180, 100, 990]
    assert robbery.energy() == [81, 150, 150]
    assert robbery.progress() == [1, 0, 0]
    with robbery.engine.begin() as conn:
        assert conn.scalar(text("SELECT robbery_shield_until BETWEEN now() + interval '359 minutes' "
                                "AND now() + interval '6 hours' FROM wallet WHERE user_id = 103"))
        conn.execute(text("UPDATE wallet SET robbery_shield_until = now() - interval '1 second' WHERE user_id = 103"))
    robbery.attempt(102)
    assert robbery.wallets() == [180, 179, 981]


def test_thief_luck_i_is_spent_once_across_concurrent_rolls(robbery):
    robbery.effect()
    robbery.roll.random = lambda: 0.8
    with robbery.engine.begin() as conn:
        conn.execute(text("UPDATE wallet SET gold = 20000 WHERE user_id = 103"))
    run_contending_operations(
        robbery.engine, robbery.sessions, robbery.attempt, lambda: robbery.attempt(target=102), locked_table="wallet",
    )
    assert robbery.wallets() == [570, 100, 19800]
    assert robbery.energy() == [12, 150, 150]
    assert robbery.active() == []
    assert robbery.progress() == [1, 0, 0]
    assert robbery.shields() == [103]


@pytest.mark.parametrize("name,roll", [("LUCK OF THE ABYSS", 0.95), ("GAMBLER'S FATE", 0.8)])
def test_thief_fine_and_independent_potions(robbery, name, roll):
    robbery.effect(name)
    robbery.roll.random = lambda: roll
    assert "30G" in robbery.attempt()
    assert robbery.wallets() == [70, 100, 1000]
    assert robbery.energy() == [81, 150, 150]
    assert robbery.shields() == []
    assert robbery.progress() == [0, 0, 0]
    assert robbery.active() == ([] if name == "LUCK OF THE ABYSS" else [name])


def test_thief_rejections_and_broke_target_preserve_luck(robbery):
    robbery.effect()
    with robbery.engine.begin() as conn:
        conn.execute(text("UPDATE wallet SET gold = 29 WHERE user_id = 101"))
    assert "30G" in robbery.attempt()
    with robbery.engine.begin() as conn:
        conn.execute(text("UPDATE wallet SET gold = 30 WHERE user_id = 101"))
        conn.execute(text("UPDATE users SET energy = 68 WHERE user_id = 101"))
    robbery.attempt()
    assert robbery.energy()[0] == 68
    with robbery.engine.begin() as conn:
        conn.execute(text("UPDATE users SET energy = 69 WHERE user_id = 101"))
        conn.execute(text("UPDATE wallet SET gold = 99 WHERE user_id = 103"))
    assert "broke" in robbery.attempt()
    assert robbery.energy()[0] == 0
    assert robbery.wallets() == [30, 100, 99]
    assert robbery.shields() == []
    assert robbery.active() == ["LUCK OF THE ABYSS"]


@pytest.mark.parametrize("roll", [0.1, 0.99])
def test_thief_rollback_restores_wallets_energy_effect_shield_and_quests(robbery, roll):
    robbery.effect()
    robbery.roll.random = lambda: roll

    @event.listens_for(robbery.sessions, "before_commit", once=True)
    def fail_commit(session):
        session.flush()
        raise RuntimeError("abort robbery")

    with pytest.raises(RuntimeError, match="abort robbery"):
        robbery.attempt()
    assert robbery.wallets() == [100, 100, 1000]
    assert robbery.energy() == [150, 150, 150]
    assert robbery.shields() == []
    assert robbery.progress() == [0, 0, 0]
    assert robbery.active() == ["LUCK OF THE ABYSS"]


@pytest.fixture
def energy_recovery(database, monkeypatch):
    from models.users_model import User

    engine, _ = database
    migrate.upgrade_database(engine)
    sessions = sessionmaker(bind=engine)
    isolate_service_imports(monkeypatch)
    from services import jobs_services, notif_services

    monkeypatch.setattr(jobs_services, "Session", sessions)
    monkeypatch.setattr(notif_services, "Session", sessions)
    clock = SimpleNamespace(tick=datetime(2026, 12, 11, 0, 6, tzinfo=timezone.utc))
    monkeypatch.setattr(jobs_services, "_current_energy_tick", lambda _session: clock.tick)
    bot = SimpleNamespace(fetch_user=AsyncMock(return_value=SimpleNamespace(send=AsyncMock())))

    def seed_players(*energies):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        ids = list(range(91001, 91001 + len(energies)))
        with sessions.begin() as session:
            session.add_all(
                User(user_id=user_id, user_name=f"Energy player {user_id}", joined=now, level=1, energy=energy)
                for user_id, energy in zip(ids, energies)
            )
        return ids

    return SimpleNamespace(
        engine=engine, sessions=sessions, service=jobs_services, clock=clock, bot=bot,
        seed_players=seed_players, run=lambda: asyncio.run(jobs_services.regen_energy_for_all(bot)),
        balances=lambda: values(engine, "SELECT energy FROM users ORDER BY user_id"),
    )


def test_energy_recovery_deduplicates_concurrent_ticks_and_replays(energy_recovery, monkeypatch):
    energy_recovery.seed_players(25)
    run_contending_operations(
        energy_recovery.engine, energy_recovery.sessions,
        energy_recovery.run, energy_recovery.run, locked_table="energy_recovery_state",
    )
    assert energy_recovery.balances() == [26]
    assert values(energy_recovery.engine, "SELECT last_tick FROM energy_recovery_state") == [energy_recovery.clock.tick]

    # A new session factory reads the same checkpoint after a restart.
    monkeypatch.setattr(energy_recovery.service, "Session", sessionmaker(bind=energy_recovery.engine))
    energy_recovery.run()
    assert energy_recovery.balances() == [26]
    energy_recovery.clock.tick += timedelta(minutes=6)
    energy_recovery.run()
    assert energy_recovery.balances() == [27]
    energy_recovery.bot.fetch_user.assert_not_awaited()


def test_energy_recovery_uses_one_bulk_update_off_the_event_loop(energy_recovery):
    players = energy_recovery.seed_players(*([49] * 30))
    calls = []
    event_loop_thread = get_ident()

    def record_sql(connection, cursor, statement, parameters, context, executemany):
        calls.append((statement, get_ident()))

    event.listen(energy_recovery.engine, "before_cursor_execute", record_sql)
    try:
        energy_recovery.run()
    finally:
        event.remove(energy_recovery.engine, "before_cursor_execute", record_sql)

    statements = [statement for statement, thread in calls if thread != event_loop_thread]
    assert len(calls) == len(statements) == 2  # Checkpoint and one UPDATE, with the clock stubbed.
    assert sum(statement.startswith("UPDATE users ") for statement in statements) == 1
    assert energy_recovery.balances() == [50] * len(players)
    assert {call.args[0] for call in energy_recovery.bot.fetch_user.await_args_list} == set(players)


@pytest.mark.parametrize("spend_first", [True, False], ids=["spend-first", "recovery-first"])
def test_energy_recovery_preserves_a_concurrent_spend(energy_recovery, spend_first):
    player, = energy_recovery.seed_players(40)
    worker = energy_recovery.service.JobsClass(player)

    def spend():
        return worker.consume_energy(20)

    operations = (spend, energy_recovery.run) if spend_first else (energy_recovery.run, spend)
    first, second = run_contending_operations(
        energy_recovery.engine, energy_recovery.sessions, *operations, locked_table="users",
    )
    assert (first if spend_first else second) is True
    assert energy_recovery.balances() == [21]


def test_concurrent_energy_spends_cannot_both_use_the_same_balance(energy_recovery):
    player, = energy_recovery.seed_players(40)
    worker = energy_recovery.service.JobsClass(player)

    def spend():
        return worker.consume_energy(30)

    assert run_contending_operations(
        energy_recovery.engine, energy_recovery.sessions, spend, spend, locked_table="users",
    ) == (True, False)
    assert energy_recovery.balances() == [10]


def test_energy_recovery_does_not_overwrite_a_concurrent_overflow_grant(energy_recovery):
    player, = energy_recovery.seed_players(49)
    worker = energy_recovery.service.JobsClass(player)

    run_contending_operations(
        energy_recovery.engine, energy_recovery.sessions,
        lambda: worker.gain_energy(5), energy_recovery.run, locked_table="users",
    )
    assert energy_recovery.balances() == [54]
    energy_recovery.bot.fetch_user.assert_not_awaited()


def test_energy_recovery_preserves_boosts_caps_and_overflow(energy_recovery):
    from models.users_model import UserEffects

    _, elite, demon, expired, _, _ = energy_recovery.seed_players(40, 48, 46, 40, 50, 54)
    with energy_recovery.sessions.begin() as session:
        session.add_all([
            UserEffects(user_id=elite, effect_name="ENERGY REGEN ELITE", strain=0),
            UserEffects(user_id=demon, effect_name="ENERGY REGEN DEMON", strain=0),
            UserEffects(
                user_id=expired, effect_name="ENERGY REGEN DEMON", strain=0,
                expire_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1),
            ),
        ])

    energy_recovery.run()
    assert energy_recovery.balances() == [41, 50, 50, 41, 50, 54]
    assert {call.args[0] for call in energy_recovery.bot.fetch_user.await_args_list} == {elite, demon}


def test_energy_recovery_rolls_back_checkpoint_and_skips_dm_when_update_fails(energy_recovery):
    player, = energy_recovery.seed_players(49)
    with energy_recovery.engine.begin() as connection:
        connection.execute(text("ALTER TABLE users ADD CONSTRAINT reject_full_energy CHECK (energy < 50)"))

    with pytest.raises(IntegrityError, match="reject_full_energy"):
        energy_recovery.run()

    assert energy_recovery.balances() == [49]
    assert values(energy_recovery.engine, "SELECT last_tick FROM energy_recovery_state") == []
    energy_recovery.bot.fetch_user.assert_not_awaited()

    with energy_recovery.engine.begin() as connection:
        connection.execute(text("ALTER TABLE users DROP CONSTRAINT reject_full_energy"))

    energy_recovery.run()
    assert energy_recovery.balances() == [50]
    energy_recovery.bot.fetch_user.assert_awaited_once_with(player)


def test_energy_full_dms_observe_committed_energy_and_isolate_discord_failures(energy_recovery, caplog):
    from models.users_model import User

    first, second, opted_out = energy_recovery.seed_players(49, 49, 49)
    with energy_recovery.sessions.begin() as session:
        session.get(User, opted_out).notif = False

    observed = []
    recipient = SimpleNamespace(send=AsyncMock())

    async def fetch_user(user_id):
        # Observe the database through a separate session before each Discord lookup.
        observed.append(energy_recovery.balances())
        if len(observed) == 1:
            raise RuntimeError("Injected Discord fetch failure")
        return recipient

    energy_recovery.bot.fetch_user.side_effect = fetch_user
    energy_recovery.run()
    energy_recovery.run()

    assert observed == [[50, 50, 50], [50, 50, 50]]
    assert {call.args[0] for call in energy_recovery.bot.fetch_user.await_args_list} == {first, second}
    recipient.send.assert_awaited_once()
    assert "Injected Discord fetch failure" in caplog.text


def test_manual_backup_and_restore_commands(database):
    engine, directory = database
    migrate.upgrade_database(engine)
    add_synthetic_progress(engine)
    env = {
        "PATH": os.environ["PATH"],
        "DB_URL": engine.url.render_as_string(hide_password=False),
        "VEYRA_BACKUP_DIR": str(directory),
    }
    cli = (
        "import dotenv, runpy; "
        "dotenv.load_dotenv = lambda *args, **kwargs: False; "
        "runpy.run_module('database.backup', run_name='__main__', alter_sys=True)"
    )

    def invoke(*args):
        result = subprocess.run(
            [sys.executable, "-B", "-c", cli, *args], cwd=ROOT, env=env,
            text=True, capture_output=True, timeout=25,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    archive = Path(invoke("backup", "--local-only"))
    assert archive.parent == directory and archive.name.startswith("veyra-manual-")
    target = invoke("restore", str(archive))
    restored = create_engine(engine.url.set(database=target))
    try:
        assert target.startswith("veyra_restore_") and target != engine.url.database
        assert values(restored, "SELECT score FROM synthetic_progress") == [317]
    finally:
        restored.dispose()


def test_encrypted_daily_backup_and_retention(database, tmp_path, monkeypatch):
    rclone = shutil.which("rclone")
    if rclone is None:
        pytest.skip("Put rclone on PATH to exercise a local encrypted remote.")
    engine, directory = database
    migrate.upgrade_database(engine)
    add_synthetic_progress(engine)

    ciphertext = tmp_path / "ciphertext"
    config = tmp_path / "rclone.conf"
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.setenv("VEYRA_BACKUP_REMOTE", "testcrypt:")
    password = subprocess.check_output([rclone, "obscure", "synthetic-crypt-password"], text=True).strip()
    config.write_text(
        f"[testcrypt]\ntype = crypt\nremote = {ciphertext}\n"
        f"filename_encryption = standard\ndirectory_name_encryption = true\npassword = {password}\n"
    )
    config.chmod(0o600)

    manual = backup.create_backup(engine.url, directory)
    for age in range(1, 9):
        day = (datetime.now(timezone.utc) - timedelta(days=age)).date().isoformat()
        shutil.copyfile(manual, directory / f"veyra-daily-{day}T030000000000Z-12345678.dump")
    subprocess.run([rclone, "copy", str(directory), "testcrypt:"], check=True)

    current = backup.run_backup(engine.url, daily=True)
    remote_files = subprocess.check_output([rclone, "lsf", "--files-only", "testcrypt:"], text=True).splitlines()
    local = {path.name for path in directory.glob("*.dump")}
    assert local == set(remote_files)
    assert len(local) == 8 and {manual.name, current.name} <= local
    assert not any(path.name in local or path.read_bytes().startswith(b"PGDMP")
                   for path in ciphertext.iterdir() if path.is_file())

    downloaded = tmp_path / "downloaded.dump"
    subprocess.run([rclone, "copyto", f"testcrypt:{current.name}", str(downloaded)], check=True)
    assert downloaded.read_bytes() == current.read_bytes()

    restored = create_engine(engine.url.set(database=backup.restore_backup(engine.url, downloaded)))
    try:
        assert values(restored, "SELECT score FROM synthetic_progress") == [317]
    finally:
        restored.dispose()
