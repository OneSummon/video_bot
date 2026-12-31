"""Verified SQLite online backups with separate retention policies."""

import asyncio
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from uuid import uuid4


class BackupKind(StrEnum):
    DAILY = "daily"
    MIGRATION = "migration"


_NAME = re.compile(r"^(daily|migration)_(\d{8}T\d{12}Z)_[0-9a-f]{32}\.sqlite3$")


def _verify_backup(path: Path) -> None:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows = db.execute("PRAGMA integrity_check").fetchall()
        if rows != [("ok",)]:
            raise RuntimeError("SQLite backup integrity check failed")


def _backup(source: Path, destination: Path, kind: BackupKind, now: datetime) -> Path:
    if now.utcoffset() is None:
        raise ValueError("backup time must be timezone-aware")
    now = now.astimezone(UTC)
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=".backup_", suffix=".tmp", dir=destination, delete=False
    ) as temp:
        temporary = Path(temp.name)
    target = destination / f"{kind.value}_{now:%Y%m%dT%H%M%S%fZ}_{uuid4().hex}.sqlite3"
    try:
        with (
            closing(
                sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
            ) as src,
            closing(sqlite3.connect(temporary)) as dst,
        ):
            src.backup(dst)
        _verify_backup(temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    _prune(destination, kind, now)
    return target


def _prune(destination: Path, kind: BackupKind, now: datetime) -> None:
    backups: list[tuple[datetime, Path]] = []
    for path in destination.iterdir():
        match = _NAME.fullmatch(path.name)
        if (
            match is None
            or match.group(1) != kind.value
            or not path.is_file()
            or path.is_symlink()
        ):
            continue
        try:
            timestamp = datetime.strptime(match.group(2), "%Y%m%dT%H%M%S%fZ").replace(
                tzinfo=UTC
            )
        except ValueError:
            continue
        backups.append((timestamp, path))
    backups.sort(reverse=True)
    if kind == BackupKind.MIGRATION:
        expired = backups[3:]
    else:
        expired = [item for item in backups if item[0] < now - timedelta(days=7)]
    for _, path in expired:
        path.unlink()


async def create_backup(
    source: Path, destination: Path, kind: BackupKind, *, now: datetime | None = None
) -> Path:
    """Create and verify a backup without blocking the event loop."""
    return await asyncio.to_thread(
        _backup, source, destination, kind, now or datetime.now(UTC)
    )
