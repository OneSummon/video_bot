"""Verify backup correctness, retention, and failure handling."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app import backup
from app.backup import BackupKind, create_backup


@pytest.mark.asyncio
async def test_live_wal_backup_and_retention(tmp_path: Path) -> None:
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "backups"
    now = datetime.now(UTC)
    with closing(sqlite3.connect(source)) as live:
        live.execute("PRAGMA journal_mode=WAL")
        live.execute("CREATE TABLE sample (value INTEGER)")
        live.execute("INSERT INTO sample VALUES (42)")
        live.commit()
        result = await create_backup(source, destination, BackupKind.DAILY, now=now)
        with closing(sqlite3.connect(result)) as restored:
            assert restored.execute("SELECT value FROM sample").fetchall() == [(42,)]
        for day in (9, 7, 0):
            await create_backup(
                source, destination, BackupKind.DAILY, now=now - timedelta(days=day)
            )
        await create_backup(source, destination, BackupKind.DAILY, now=now)
        assert len(list(destination.glob("daily_*.sqlite3"))) == 4
        for minute in range(4):
            await create_backup(
                source,
                destination,
                BackupKind.MIGRATION,
                now=now + timedelta(minutes=minute),
            )
        assert len(list(destination.glob("migration_*.sqlite3"))) == 3


@pytest.mark.asyncio
async def test_failed_validation_preserves_existing_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(source)) as db:
        db.execute("CREATE TABLE data (value INTEGER)")
    destination = tmp_path / "backups"
    original = await create_backup(source, destination, BackupKind.MIGRATION)

    def fail(_: Path) -> None:
        raise RuntimeError("integrity failure")

    monkeypatch.setattr(backup, "_verify_backup", fail)
    with pytest.raises(RuntimeError, match="integrity failure"):
        await create_backup(source, destination, BackupKind.MIGRATION)
    assert original.exists()
    assert list(destination.glob("*.tmp")) == []


def test_corrupt_backup_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.sqlite3"
    path.write_bytes(b"not a database")
    with pytest.raises(sqlite3.DatabaseError):
        backup._verify_backup(path)
