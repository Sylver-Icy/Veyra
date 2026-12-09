"""Apply database migrations and prepare the initial catalog."""

import logging
import sys
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
if __package__ is None:
    sys.path.append(str(ROOT))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv(ROOT / "veyra.env")

    from database.migrate import MigrationError, upgrade_database
    from database.seed import seed_core_data
    from database.sessionmaker import engine

    try:
        upgrade_database(engine)
    except MigrationError as error:
        logging.error("%s", error)
        sys.exit(1)

    seed_core_data(engine)
    print("Database migrations are up to date and core seed rows are present.")
