"""Opt-in tests that own and clean up their PostgreSQL cluster."""

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from psycopg2 import connect, sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from database import backup, migrate


ROOT = Path(__file__).resolve().parents[2]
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


def values(engine, statement):
    with engine.connect() as connection:
        return connection.execute(text(statement)).scalars().all()


def deploy_pending_revision(tmp_path, monkeypatch, *, fails=False):
    revisions = tmp_path / "migrations"
    shutil.copytree(ROOT / "migrations", revisions, ignore=shutil.ignore_patterns("__pycache__"))
    filename = revisions / "versions" / "0002_test_upgrade.py"
    filename.write_text(
        "from alembic import op\n"
        "revision = '0002'\n"
        "down_revision = '0001'\n"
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
        assert values(engine, "SELECT version_num FROM alembic_version") == ["0001"]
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
    assert values(engine, "SELECT version_num FROM alembic_version") == ["0002"]
    assert values(engine, "SELECT upgraded FROM synthetic_progress") == [True]
    migrate.upgrade_database(engine)
    assert list(directory.glob("*.dump")) == [archive]

    target = backup.restore_backup(engine.url, archive)
    assert target.startswith("veyra_restore_") and target != engine.url.database
    restored = create_engine(engine.url.set(database=target))
    try:
        assert values(restored, "SELECT version_num FROM alembic_version") == ["0001"]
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
    assert values(engine, "SELECT version_num FROM alembic_version") == ["0001"]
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
    assert values(engine, "SELECT version_num FROM alembic_version") == ["0001"]
    assert values(engine, """
        SELECT column_name FROM information_schema.columns WHERE table_name = 'synthetic_progress'
    """) == ["score"]


def test_unversioned_database_with_objects_is_backed_up(database):
    engine, directory = database
    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA existing_schema"))

    migrate.upgrade_database(engine)

    assert len(list(directory.glob("veyra-pre-migration-*.dump"))) == 1
    assert values(engine, "SELECT version_num FROM alembic_version") == ["0001"]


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
