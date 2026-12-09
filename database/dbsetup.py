"""Apply database migrations and prepare the initial catalog."""

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config


ROOT = Path(__file__).resolve().parents[1]
if __package__ is None:
    sys.path.append(str(ROOT))


if __name__ == "__main__":
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")

    from database.seed import seed_core_data
    from database.sessionmaker import engine

    seed_core_data(engine)
    print("Database migrations are up to date and core seed rows are present.")
