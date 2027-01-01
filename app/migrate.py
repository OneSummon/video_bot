"""Protect populated databases before an Alembic upgrade."""

import asyncio

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from alembic import command
from app.backup import BackupKind, create_backup
from app.config.settings import Database
from app.database import open_database


async def upgrade(settings: Database) -> None:
    config = Config("alembic.ini")
    config.attributes["database_path"] = settings.path
    if await asyncio.to_thread(
        lambda: settings.path.exists() and settings.path.stat().st_size > 0
    ):
        async with open_database(settings.path) as db, db.engine.connect() as conn:
            revision = await conn.run_sync(
                lambda c: MigrationContext.configure(c).get_current_revision()
            )
        head = await asyncio.to_thread(
            lambda: ScriptDirectory.from_config(config).get_current_head()
        )
        if revision != head:
            await create_backup(
                settings.path, settings.backup_path, BackupKind.MIGRATION
            )
    await asyncio.to_thread(command.upgrade, config, "head")
