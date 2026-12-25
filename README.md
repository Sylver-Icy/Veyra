<img src="banner.png" alt="Veyra" width="100%" />

# Veyra

Veyra is a private Discord RPG set in Natlade. Make friends with her, earn gold, brew potions, collect gear and take on Veyra and Bardok in a 15-stage campaign. Play against other players through free matchmaking or direct gold challenges.

## Start playing

1. Send `!helloVeyra` in a permitted server channel. Reply **Yes** in the same channel within 30 seconds.
2. Check `/check inventory` for a Training Blade, Purple Flowers and two Bags of Gold. Each `!use Bag of Gold` adds 100 gold to your wallet.
3. Try `/work knight` for gold or `/work miner` for resources. Check `/quest` for a timed objective.
4. Choose Battle in `/tutorial` for optional practice, join `/open_to_battle` for free PvP or start `/campaign` for a solo fight.

Use `/help` to browse commands, `/commandhelp` for one command and `/details` for a topic. The [game guide](Documentation.md) includes the [command reference](Documentation.md#command-reference), [job rewards](Documentation.md#jobs-and-energy) and [gear rules](Documentation.md#combat-and-gear).

## Run a development instance

Use a separate test Discord application, test guild and PostgreSQL database. Startup applies migrations and synchronizes the seed catalogue. Once connected, the bot syncs commands and starts scheduled jobs. Review the [guild and channel settings](Documentation.md#discord-configuration) before connecting.

From the repository root, install Python 3.11, PostgreSQL and matching client tools, including `pg_dump` and `pg_restore`. Create an empty database owned by the development role. Set up the virtual environment with these commands on macOS or Linux.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Enable the **Server Members** and **Message Content** intents in the Discord Developer Portal. Install the bot with application commands in the test guild. Set these variables in the environment or in a private, untracked `veyra.env` at the repository root. Replace the placeholders locally.

```dotenv
DISCORD_TOKEN=<bare test bot token>
DB_URL=postgresql+psycopg2://veyra_dev@localhost:5432/veyra_dev
ENABLE_TALK_TO_VEYRA=false
```

Use a synchronous PostgreSQL driver. `DB_URL` selects the active database even when `TEST_DB_URL` is set. Scripted dialogue and gameplay work with external chat off. See [optional conversations](Documentation.md#optional-conversations) before enabling it.

```sh
python veyra.py
```

All 14 cogs must load before Discord login. Check logs for configuration, migration, cog and scheduler errors. To prepare the database without logging into Discord, run `python database/dbsetup.py`. See [database operations](deploy/backups.md) for guarded migrations, daily backups and restoration.

## Tests

`python -m pytest` runs the subset configured in [pytest.ini](pytest.ini). To include every unit test file and the disposable PostgreSQL integration tests, run as a non-root user with PostgreSQL binaries installed. Substitute their actual directory below.

```sh
VEYRA_TEST_PG_BIN=/path/to/postgresql/bin python -m pytest -o 'python_files=test_*.py' tests
```

Check the skip summary. PostgreSQL tests need `VEYRA_TEST_PG_BIN` and the local encrypted upload test needs `rclone`. These tests do not establish live Discord permissions or remote backup delivery.

[Developer reference](Documentation.md#developer-reference) · [Database operations](deploy/backups.md) · [Proprietary license](LICENSE)
