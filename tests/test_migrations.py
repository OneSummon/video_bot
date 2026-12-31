"""Verify migration generation and execution against disposable SQLite."""

import io
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from alembic.config import Config
from alembic.script import Script, ScriptDirectory
from sqlalchemy import Column, Integer, Table

from alembic import command
from app.database import Base


def test_generate_review_and_apply_revision(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    migration_dir = tmp_path / "alembic"
    shutil.copytree(root / "alembic", migration_dir)
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(migration_dir))
    config.attributes["database_path"] = tmp_path / "test.sqlite3"
    command.upgrade(config, "head")
    table = Table("example", Base.metadata, Column("id", Integer, primary_key=True))
    try:
        revision = command.revision(config, message="example", autogenerate=True)
        assert isinstance(revision, Script)
        assert (
            ScriptDirectory.from_config(config).get_current_head() == revision.revision
        )
        assert "create_table" in Path(revision.path).read_text(encoding="utf-8")
        output = io.StringIO()
        config.output_buffer = output
        command.upgrade(config, "head", sql=True)
        assert "CREATE TABLE example" in output.getvalue()
        command.upgrade(config, "head")
        with closing(sqlite3.connect(tmp_path / "test.sqlite3")) as connection:
            row = connection.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()
            assert row == (revision.revision,)
            assert (
                connection.execute("PRAGMA table_info(example)").fetchone() is not None
            )
    finally:
        Base.metadata.remove(table)
