"""Configure Alembic from Veyra's DB_URL and model metadata."""

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from alembic.util import CommandError
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from models.users_model import Base


config = context.config
startup_connection = config.attributes.get("connection")
if startup_connection is None and config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def configured_database_url():
    load_dotenv(Path(__file__).resolve().parents[1] / "veyra.env")
    db_url = os.getenv("DB_URL", "")
    if not db_url.strip():
        raise CommandError("DB_URL is required to run database migrations.")

    try:
        database_url = make_url(db_url)
        if database_url.get_backend_name() != "postgresql" or database_url.get_dialect().is_async:
            raise CommandError("Database migrations require a synchronous PostgreSQL DB_URL.")
    except (ArgumentError, ValueError):
        raise CommandError("DB_URL must be a valid PostgreSQL connection URL with a recognized driver.") from None
    return database_url


def run_migrations_offline():
    context.configure(
        url=configured_database_url(),
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online(connection):
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
elif startup_connection is not None:
    run_migrations_online(startup_connection)
else:
    engine = create_engine(configured_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        run_migrations_online(connection)
