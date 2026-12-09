"""Apply startup migrations after checking the current database revision."""

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text

from database.backup import BackupError, backup_directory, create_backup


logger = logging.getLogger(__name__)
ALEMBIC_CONFIG = Path(__file__).resolve().parents[1] / "alembic.ini"
MIGRATION_LOCK = 848562670, 1
HAS_DATABASE_OBJECTS = text("""
    SELECT EXISTS (
        SELECT 1 FROM pg_catalog.pg_namespace
        WHERE nspname NOT IN ('public', 'information_schema') AND nspname !~ '^pg_'
    ) OR EXISTS (
        SELECT 1 FROM pg_catalog.pg_depend
        WHERE refclassid = 'pg_namespace'::regclass AND refobjid = to_regnamespace('public')
    ) OR EXISTS (
        SELECT 1 FROM pg_catalog.pg_extension WHERE extname <> 'plpgsql'
    ) OR EXISTS (
        SELECT 1 FROM pg_catalog.pg_largeobject_metadata
    )
""")


class MigrationError(RuntimeError):
    """A database startup error with a message safe to log."""


def upgrade_database(engine):
    """Serialize the revision check, pre-migration backup, and upgrade."""
    stage = "read the Alembic revision"
    try:
        config = Config(str(ALEMBIC_CONFIG))
        head = ScriptDirectory.from_config(config).get_current_head()
        if head is None:
            raise MigrationError("No Alembic migration head is configured.")

        with engine.begin() as connection:
            connection.execute(
                text("SELECT pg_advisory_xact_lock(:namespace, :key)"),
                {"namespace": MIGRATION_LOCK[0], "key": MIGRATION_LOCK[1]},
            )
            if MigrationContext.configure(connection).get_current_heads() == (head,):
                logger.info("Database schema is already at Alembic revision %s", head)
                return

            if connection.execute(HAS_DATABASE_OBJECTS).scalar_one():
                stage = "create a verified pre-migration backup"
                snapshot = connection.execute(text("SELECT pg_export_snapshot()")).scalar_one()
                create_backup(engine.url, backup_directory(), kind="pre-migration", snapshot=snapshot)

            stage = "apply pending Alembic migrations"
            config.attributes["connection"] = connection
            command.upgrade(config, head)
            if MigrationContext.configure(connection).get_current_heads() != (head,):
                raise MigrationError("The database did not reach the expected Alembic revision.")
    except MigrationError:
        raise
    except BackupError as error:
        raise MigrationError(f"Could not {stage}. {error}") from None
    except Exception as error:
        raise MigrationError(f"Could not {stage} ({type(error).__name__}).") from None

    logger.info("Database schema migrated to Alembic revision %s", head)
