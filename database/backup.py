"""Create, publish, and restore PostgreSQL custom archives."""

import argparse
import logging
import os
import re
import subprocess
from configparser import ConfigParser, Error as ConfigError
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from fcntl import LOCK_EX, flock
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import psycopg2
from dotenv import load_dotenv
from psycopg2 import sql
from psycopg2.extensions import make_dsn, parse_dsn
from sqlalchemy.dialects.postgresql.psycopg2 import PGDialect_psycopg2
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


logger = logging.getLogger(__name__)
DAILY_ARCHIVE = re.compile(r"veyra-daily-(\d{4}-\d{2}-\d{2})T\d{12}Z-[0-9a-f]{8}\.dump")
DAILY_RETENTION = 7


class BackupError(RuntimeError):
    """An operations error with a message safe to log."""


def backup_directory():
    return Path(os.getenv("VEYRA_BACKUP_DIR") or "~/.local/state/veyra/backups").expanduser().resolve()


def _connection_options(db_url):
    try:
        url = make_url(db_url)
        if url.get_backend_name() != "postgresql":
            raise BackupError("DB_URL must point to PostgreSQL.")
        args, options = PGDialect_psycopg2().create_connect_args(url)
        return parse_dsn(make_dsn(*args, **options))
    except (ArgumentError, ValueError, psycopg2.Error):
        raise BackupError("DB_URL is invalid for the PostgreSQL backup tools.") from None


@contextmanager
def _postgres_service(options):
    # A private temporary file keeps connection parameters out of process arguments.
    if "service" in options or os.getenv("PGSERVICE"):
        raise BackupError("Set the PostgreSQL connection parameters directly in DB_URL for backup and restore.")
    with NamedTemporaryFile(mode="w", encoding="utf-8") as service:
        service.write("[veyra_archive]\n")
        for key, value in options.items():
            if value != value.rstrip() or "\n" in value or "\r" in value or len(f"{key}={value}".encode()) > 1022:
                raise BackupError("A DB_URL option cannot be represented safely in a PostgreSQL service file.")
            service.write(f"{key}={value}\n")
        service.flush()
        yield {**os.environ, "PGSERVICEFILE": service.name}


def _run(stage, *command, env=None, capture=False):
    child_env = (os.environ if env is None else env).copy()
    for secret in ("DB_URL", "TEST_DB_URL", "DISCORD_TOKEN", "CONVO_MODEL_API_KEY", "OPENAI_API_KEY"):
        child_env.pop(secret, None)
    try:
        result = subprocess.run(
            command,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            check=True,
        )
    except FileNotFoundError:
        raise BackupError(f"{stage} failed. Install {command[0]} and put it on PATH.") from None
    except subprocess.CalledProcessError as error:
        raise BackupError(f"{stage} failed with exit status {error.returncode}.") from None
    except OSError as error:
        raise BackupError(f"{stage} failed ({type(error).__name__}).") from None
    return result.stdout


def _verify_archive(archive):
    with archive.open("rb") as handle:
        if handle.read(5) != b"PGDMP":
            raise BackupError("Expected a PostgreSQL custom archive.")
    # Render the complete archive to the null device to read its data as well as its TOC.
    _run("Archive verification", "pg_restore", "--file", os.devnull, str(archive))


def create_backup(db_url, directory, *, kind="manual", snapshot=None):
    """Publish a local archive only after the dump and full readback succeed."""
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%S%fZ")
    archive = directory / f"veyra-{kind}-{timestamp}-{uuid4().hex[:8]}.dump"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(prefix=".veyra-", dir=directory, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        options = _connection_options(db_url)
        snapshot_args = ("--snapshot", snapshot) if snapshot else ()
        with _postgres_service(options) as env:
            _run(
                "pg_dump", "pg_dump", "--no-password", "--format=custom", "--lock-wait-timeout=30s",
                "--dbname=service=veyra_archive", "--file", str(temporary), *snapshot_args, env=env,
            )
        _verify_archive(temporary)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info("Verified local backup %s (%d bytes)", archive.name, archive.stat().st_size)
    return archive


def _crypt_remote():
    remote = os.getenv("VEYRA_BACKUP_REMOTE", "").strip().rstrip("/")
    name, separator, _ = remote.partition(":")
    if not separator or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9 ._-]*", name):
        raise BackupError("Set VEYRA_BACKUP_REMOTE to a named rclone crypt remote.")
    config = ConfigParser(interpolation=None)
    try:
        config.read_string(_run("rclone configuration check", "rclone", "config", "redacted", name, capture=True))
    except ConfigError:
        raise BackupError("Could not read the rclone remote type.") from None
    # A configured crypt remote can still be overridden or set to encrypt only names.
    prefix = f"RCLONE_CONFIG_{name.upper()}_"
    if os.getenv(prefix + "TYPE", config.get(name, "type", fallback="")) != "crypt":
        raise BackupError("VEYRA_BACKUP_REMOTE must use the rclone crypt backend.")

    no_data_encryption = (
        config.get(name, "no_data_encryption", fallback="false"),
        os.getenv(prefix + "NO_DATA_ENCRYPTION", "false"),
        os.getenv("RCLONE_CRYPT_NO_DATA_ENCRYPTION", "false"),
        os.getenv("RCLONE_NO_DATA_ENCRYPTION", "false"),
    )
    if any(value not in {"0", "f", "F", "false", "False", "FALSE"} for value in no_data_encryption):
        raise BackupError("The rclone crypt remote must encrypt file contents.")
    return remote


def _remote_file(remote, name):
    return remote + ("" if remote.endswith(":") else "/") + name


def _upload(archive, remote):
    incoming = _remote_file(remote, ".incoming")
    staged = _remote_file(incoming, archive.name)
    _run("Encrypted backup upload", "rclone", "copyto", str(archive), staged)
    matched = _run(
        "Uploaded backup verification", "rclone", "check",
        str(archive.parent), incoming, "--download", "--one-way",
        "--include", f"/{archive.name}", "--match", "-", capture=True,
    )
    if archive.name not in matched.splitlines():
        raise BackupError("The uploaded archive could not be matched to the local copy.")
    _run("Backup publication", "rclone", "moveto", staged, _remote_file(remote, archive.name))
    logger.info("Uploaded and verified encrypted backup %s", archive.name)


def _expired_daily_archives(names):
    days = set()
    for name in sorted(names, reverse=True):
        match = DAILY_ARCHIVE.fullmatch(name)
        if match is None:
            continue
        day = match.group(1)
        if day in days or len(days) == DAILY_RETENTION:
            yield name
        else:
            days.add(day)


def _prune_daily(directory, remote):
    names = _run("Remote daily backup listing", "rclone", "lsf", "--files-only", "--max-depth", "1", remote, capture=True)
    for name in _expired_daily_archives(names.splitlines()):
        _run("Remote daily backup pruning", "rclone", "deletefile", _remote_file(remote, name))
        logger.info("Pruned remote daily backup %s", name)
    for name in _expired_daily_archives(path.name for path in directory.iterdir() if path.is_file()):
        (directory / name).unlink()
        logger.info("Pruned local daily backup %s", name)


def run_backup(db_url, *, daily=False, local_only=False):
    directory = backup_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / ".backup.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        archive = create_backup(db_url, directory, kind="daily" if daily else "manual")
        if not local_only:
            remote = _crypt_remote()
            _upload(archive, remote)
            if daily:
                _prune_daily(directory, remote)
        return archive


def restore_backup(db_url, archive, *, target=None, maintenance_database="postgres"):
    """Restore into a new database on the configured PostgreSQL server."""
    archive = archive.expanduser().resolve(strict=True)
    _verify_archive(archive)

    options = _connection_options(db_url)
    if target is None:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        target = f"veyra_restore_{timestamp}_{uuid4().hex[:8]}"
    if not target.strip() or "\0" in target or len(target.encode()) > 63:
        raise BackupError("The restore database name must be nonempty and at most 63 bytes.")
    if target in {options.get("dbname"), maintenance_database}:
        raise BackupError("Choose a new, separate database for restoration.")

    with _postgres_service({**options, "dbname": target}) as env:
        try:
            with closing(psycopg2.connect(**{**options, "dbname": maintenance_database})) as connection:
                connection.autocommit = True
                with connection.cursor() as cursor:
                    cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(target)))
        except psycopg2.errors.DuplicateDatabase:
            raise BackupError("The restore database already exists. Choose a new name.") from None
        except psycopg2.Error as error:
            raise BackupError(f"Could not create the restore database ({type(error).__name__}).") from None

        logger.info("Created separate restore database %s", target)
        _run(
            "Archive restore", "pg_restore", "--no-password", "--single-transaction",
            "--no-owner", "--no-privileges", "--dbname=service=veyra_archive", str(archive), env=env,
        )
    logger.info("Restored %s into %s", archive.name, target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    backup = subcommands.add_parser("backup", help="Create and upload a verified archive.")
    mode = backup.add_mutually_exclusive_group()
    mode.add_argument("--daily", action="store_true", help="Publish a daily backup and retain seven backup days.")
    mode.add_argument("--local-only", action="store_true", help="Create a verified manual archive without uploading.")
    restore = subcommands.add_parser("restore", help="Restore an archive into a new database.")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--target-db", help="Name of the new database. Defaults to a generated name.")
    restore.add_argument("--maintenance-db", default="postgres", help="Database used to create the restore target.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv(Path(__file__).resolve().parents[1] / "veyra.env")
    db_url = os.getenv("DB_URL", "")
    if not db_url.strip():
        logger.error("DB_URL is required.")
        return 1
    try:
        if args.command == "backup":
            print(run_backup(db_url, daily=args.daily, local_only=args.local_only))
        else:
            print(restore_backup(db_url, args.archive, target=args.target_db, maintenance_database=args.maintenance_db))
    except BackupError as error:
        logger.error("%s", error)
        return 1
    except OSError as error:
        logger.error("Could not finish the database operation (%s).", type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
