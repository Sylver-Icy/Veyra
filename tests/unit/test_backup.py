import subprocess
from unittest.mock import Mock

import pytest

from database import backup


def test_daily_retention_expires_duplicate_days_and_preserves_manual_archives():
    daily = [f"veyra-daily-2026-12-{day:02d}T030000000000Z-12345678.dump" for day in range(1, 9)]
    newer = "veyra-daily-2026-12-08T030000000001Z-fedcba98.dump"
    other = [
        "veyra-manual-2026-12-01T030000000000Z-12345678.dump",
        "veyra-pre-migration-2026-12-01T030000000000Z-12345678.dump",
        "unrelated.dump",
    ]

    assert set(backup._expired_daily_archives(daily + [newer] + other)) == {daily[0], daily[-1]}


@pytest.mark.parametrize("failing_step", ["create_backup", "_upload"])
def test_failed_daily_run_does_not_prune(failing_step, tmp_path, monkeypatch):
    monkeypatch.setenv("VEYRA_BACKUP_DIR", str(tmp_path))
    create = Mock(return_value=tmp_path / "today.dump")
    upload = Mock()
    prune = Mock()
    monkeypatch.setattr(backup, "create_backup", create)
    monkeypatch.setattr(backup, "_crypt_remote", Mock(return_value="testcrypt:"))
    monkeypatch.setattr(backup, "_upload", upload)
    monkeypatch.setattr(backup, "_prune_daily", prune)
    getattr(backup, failing_step).side_effect = backup.BackupError("Injected backup failure")

    with pytest.raises(backup.BackupError, match="Injected backup failure"):
        backup.run_backup("offline", daily=True)

    prune.assert_not_called()


def test_rejects_plaintext_remote(monkeypatch):
    monkeypatch.setenv("VEYRA_BACKUP_REMOTE", "testdrive:backups")
    monkeypatch.setattr(backup, "_run", Mock(return_value="[testdrive]\ntype = drive\n"))

    with pytest.raises(backup.BackupError, match="crypt backend"):
        backup._crypt_remote()


def test_rejects_plaintext_remote_override(monkeypatch):
    monkeypatch.setenv("VEYRA_BACKUP_REMOTE", "test-crypt:")
    monkeypatch.setenv("RCLONE_CONFIG_TEST-CRYPT_TYPE", "drive")
    monkeypatch.setattr(backup, "_run", Mock(return_value="[test-crypt]\ntype = crypt\n"))

    with pytest.raises(backup.BackupError, match="crypt backend"):
        backup._crypt_remote()


@pytest.mark.parametrize("source", ["config", "RCLONE_CONFIG_TESTCRYPT_NO_DATA_ENCRYPTION", "RCLONE_CRYPT_NO_DATA_ENCRYPTION"])
def test_rejects_crypt_with_file_encryption_disabled(source, monkeypatch):
    monkeypatch.setenv("VEYRA_BACKUP_REMOTE", "testcrypt:")
    config = "[testcrypt]\ntype = crypt\n"
    if source == "config":
        config += "no_data_encryption = true\n"
    else:
        monkeypatch.setenv(source, "true")
    monkeypatch.setattr(backup, "_run", Mock(return_value=config))

    with pytest.raises(backup.BackupError, match="encrypt file contents"):
        backup._crypt_remote()


def test_tool_failure_does_not_include_diagnostic_secrets(monkeypatch):
    failure = subprocess.CalledProcessError(1, ["pg_dump"], stderr="synthetic-secret-from-tool")
    command = Mock(side_effect=failure)
    monkeypatch.setattr(backup.subprocess, "run", command)
    monkeypatch.setenv("DB_URL", "synthetic-database-url")
    monkeypatch.setenv("DISCORD_TOKEN", "synthetic-bot-token")

    with pytest.raises(backup.BackupError, match=r"pg_dump failed with exit status 1\.") as error:
        backup._run("pg_dump", "pg_dump", "--no-password")

    assert "synthetic-secret-from-tool" not in str(error.value)
    assert "DB_URL" not in command.call_args.kwargs["env"]
    assert "DISCORD_TOKEN" not in command.call_args.kwargs["env"]
