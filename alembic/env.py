"""Alembic environment for the application's async SQLite database."""

import asyncio
import os
from pathlib import Path

from sqlalchemy import URL
from sqlalchemy.engine import Connection

from alembic import context
from app import models
from app.config.settings import Database
from app.database import open_database

config = context.config
target_metadata = models.Base.metadata
database_path = Path(
    config.attributes.get(
        "database_path", os.environ.get("DATABASE__PATH", Database().path)
    )
)


def run_migrations_offline() -> None:
    url = URL.create("sqlite+aiosqlite", database=str(database_path))
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def migrate(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, render_as_batch=True
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    async with (
        open_database(database_path) as database,
        database.engine.connect() as connection,
    ):
        await connection.run_sync(migrate)


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
