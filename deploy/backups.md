# Veyra database operations

[Project setup](../README.md) · [Startup sequence](../Documentation.md#startup) · [Manual backup](#manual-backup) · [Restore drill](#restore-to-a-separate-database)

## Startup and upgrades

Create an empty PostgreSQL database once. Install the Python requirements and PostgreSQL client tools, then set `DB_URL` and `DISCORD_TOKEN` in the bot's environment or its private `veyra.env`. Use a `pg_dump` and `pg_restore` client version that supports the PostgreSQL server version.

Veyra checks the Alembic revision after validating configuration. If it finds pending migrations in a database with existing objects, it first writes a verified, local pre-migration archive to `VEYRA_BACKUP_DIR`. A fresh empty database skips this step. Backup or migration failure stops startup before seed synchronization, cog loading, and Discord login. The bot's PostgreSQL role needs permission to apply its migrations and read the database for its pre-migration dump.

On a deploy, stop the old bot process before starting the new version so writes from the old version cannot land after the backup snapshot. One VPS can run the bot and the backup timer, and PostgreSQL can be local or hosted separately. To apply the same guarded upgrades and synchronize the seed catalog without connecting to Discord, run `python database/dbsetup.py` from the checkout. Use `alembic check` to inspect schema drift. Keep `alembic upgrade head` for empty databases and controlled testing since the direct Alembic command bypasses the application backup step.

Local archives default to `~/.local/state/veyra/backups`. On the VPS, set `VEYRA_BACKUP_DIR=/var/lib/veyra-backups` in the bot's configuration if it should use the same state directory as the timer. Local files contain plaintext database data and are created with owner-only file permissions. Keep the directory private and use encrypted disk storage when available. The timer expires daily archives. Pre-migration and manual archives are kept for release recovery and can be removed once you no longer need them.

## Linux VPS setup

The unit files assume checkout path `/opt/veyra`, virtual environment `/opt/veyra/.venv`, and service account `veyra`. Adjust the unit and commands if your paths differ. Install the PostgreSQL client binaries and [rclone](https://rclone.org/install/) on the VPS. Use an rclone release that supports `config redacted` and `check --download`.

Create the system account if needed, then prepare the private directories and virtual environment. Run the checkout and pip commands as the account that owns the deployment files.

```bash
sudo useradd --system --create-home --home-dir /var/lib/veyra --shell /usr/sbin/nologin veyra
sudo install -d -m 0750 /etc/veyra
sudo install -d -o veyra -g veyra -m 0700 /var/lib/veyra /var/lib/veyra-backups

cd /opt/veyra
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Create `/etc/veyra/backup.env` with owner `root`, mode `0600`, and the settings below. The service manager reads this file before launching the unprivileged service. Fill in the database URL on the VPS. The timer needs a PostgreSQL role that can connect and read the full Veyra database, including all rows and sequences used by the dump.

```ini
DB_URL=postgresql+psycopg2://backup_user@database-host:5432/veyra
RCLONE_CONFIG=/var/lib/veyra/rclone.conf
VEYRA_BACKUP_REMOTE=veyra_crypt:
```

Credentials can come from your host's secret store or a mode-`0600` libpq password file accessible to the service account. Set `PGPASSFILE` in the environment file if the password file is outside the account's home directory. DB_URL passwords, when present, should be URL-encoded. The backup commands put connection parameters in a temporary private service file. Keep all credential files and rclone tokens out of Git. [PostgreSQL password files](https://www.postgresql.org/docs/17/libpq-pgpass.html)

### Configure Google Drive and encryption

1. Run `sudo -u veyra rclone --config /var/lib/veyra/rclone.conf config`. Create a Google Drive remote called `veyra_drive`. Use an account or folder intended for backups. The `drive.file` scope works for a backup folder created by rclone. For a headless VPS, answer no to browser authorization and run the displayed `rclone authorize` command on a machine with a browser. Paste the returned token into the VPS prompt over SSH. [Google Drive backend](https://rclone.org/drive/#scopes) · [Headless authorization](https://rclone.org/remote_setup/)
2. In the same config, create a `crypt` remote named `veyra_crypt` with underlying path `veyra_drive:VeyraBackups`, standard filename encryption, and directory name encryption enabled. Generate a strong crypt password and salt. Keep a securely stored recovery copy of the crypt settings or config file since the encrypted archives require the same keys to restore. Set `/var/lib/veyra/rclone.conf` to mode `0600` and owner `veyra`. The service account needs write access for token refresh. [rclone crypt setup](https://rclone.org/crypt/)
3. Point the backup setting and any recovery download at `veyra_crypt:`. Keep file data encryption enabled. The backup command checks the remote type and file encryption setting before upload.

### Enable and inspect the independent timer

```bash
sudo install -m 0644 deploy/systemd/veyra-backup.service deploy/systemd/veyra-backup.timer /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/veyra-backup.service /etc/systemd/system/veyra-backup.timer
sudo systemctl daemon-reload
sudo systemctl start veyra-backup.service
sudo journalctl -u veyra-backup.service -n 50 --no-pager
sudo systemctl enable --now veyra-backup.timer
systemctl list-timers veyra-backup.timer
```

The timer runs daily at 03:00 UTC and catches up after downtime. Each run creates a custom PostgreSQL archive and reads the full archive with `pg_restore` to verify it. Rclone uploads through the encrypted remote into an incoming folder, downloads through crypt for byte comparison, then publishes the verified object. The job keeps one archive per UTC day for the seven newest backup days on local and remote storage. It prunes only after verification and publication succeed. The journal records the archive name, results, and the failure stage with exit status. A failed upload leaves the verified local archive available. [systemd timers](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html) · [rclone download check](https://rclone.org/commands/rclone_check/)

## Manual backup

Run from the project root with the virtual environment active. The CLI reads `DB_URL` from the process environment or `veyra.env`. The systemd service loads `/etc/veyra/backup.env` separately. For a manual upload, set `VEYRA_BACKUP_REMOTE` to your crypt remote and point `RCLONE_CONFIG` at the same config used by the timer. A local-only backup needs no rclone configuration.

```bash
python -m database.backup backup
python -m database.backup backup --local-only
```

The first command creates and verifies an encrypted remote copy. The second creates a local archive, for example immediately before an update. Both print the local archive path and keep manual archives outside daily retention. To copy a pre-migration archive off-host manually, use `rclone copyto` with the crypt destination. [PostgreSQL custom archives](https://www.postgresql.org/docs/17/app-pgdump.html)

## Restore to a separate database

Run a restore drill before launch and after changing the backup setup. Archive verification reads every entry through `pg_restore` without executing the SQL. A restore drill checks that PostgreSQL can actually recreate the schema and data.

Use a trusted archive. If recovering from Drive, first download it through the same crypt configuration. Work in a private local directory so the decrypted archive is protected.

```bash
umask 077
rclone lsf veyra_crypt:
rclone copyto veyra_crypt:ARCHIVE.dump ./ARCHIVE.dump
python -m database.backup restore ./ARCHIVE.dump
```

The command verifies the archive and creates a new database with a generated `veyra_restore_...` name on the PostgreSQL server configured by `DB_URL`. Provide `--target-db veyra_recovery` to choose a different new name or `--maintenance-db NAME` if your server uses a maintenance database other than `postgres`. Run with a role permitted to create a database. The command rejects existing targets and uses `pg_restore --single-transaction --no-owner --no-privileges`. It prints the new database name on success. If restore fails after creation, the separate database remains available to inspect and the restore transaction rolls back. Keep the application connection pointed at the original database until you have checked the restored schema, player data, and app permissions. Provision any grants the application role needs before cutover. [PostgreSQL restore options](https://www.postgresql.org/docs/17/app-pgrestore.html)

## Disposable verification

The integration tests start their own PostgreSQL cluster on a private Unix socket and create their own databases. Run as a non-root user so `initdb` can start. Set `VEYRA_TEST_PG_BIN` to the directory containing `initdb`, `pg_ctl`, `pg_dump`, and `pg_restore`. The encrypted upload test uses a local rclone crypt remote when rclone is on PATH.

```bash
VEYRA_TEST_PG_BIN=/path/to/postgresql/bin python -m pytest tests/integration/test_database_operations.py
```
