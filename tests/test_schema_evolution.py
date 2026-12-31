"""Verify the revision chain preserves data and schema integrity."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command


@pytest.mark.parametrize(
    "revision",
    ["base", "0001_users_titles", "0002_favorites", "0003_history", "0004_video_cache"],
)
def test_upgrade_from_earlier_revisions(tmp_path: Path, revision: str) -> None:
    config = Config("alembic.ini")
    path = tmp_path / "evolution.sqlite3"
    config.attributes["database_path"] = path
    command.upgrade(config, revision)
    if revision != "base":
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                "INSERT INTO users (telegram_id, created_at) VALUES (?, ?)",
                (1234567890123, "2026-01-01 00:00:00"),
            )
            connection.execute(
                "INSERT INTO titles (id, tmdb_id, media_type, metadata_updated_at) "
                "VALUES (?, ?, ?, ?)",
                (1, 10, "movie", "2026-01-01 00:00:00"),
            )
            if revision != "0001_users_titles":
                connection.execute(
                    "INSERT INTO favorites (user_id, title_id, added_at) "
                    "VALUES (?,?,?)",
                    (1234567890123, 1, "2026-01-01 00:00:00"),
                )
            if revision in {"0003_history", "0004_video_cache"}:
                connection.execute(
                    "INSERT INTO history (user_id,title_id,delivered_at) "
                    "VALUES (?,?,?)",
                    (1234567890123, 1, "2026-01-01 00:00:00"),
                )
            if revision == "0004_video_cache":
                connection.execute(
                    "INSERT INTO video_cache "
                    "(title_id,source_id,file_id,file_unique_id,resolution,"
                    "audio_version,size,saved_at) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        1,
                        3,
                        "file",
                        "unique",
                        "1080p",
                        "dub",
                        100,
                        "2026-01-01 00:00:00",
                    ),
                )
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    command.check(config)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        index_names = {
            row[1] for row in connection.execute("PRAGMA index_list(history)")
        }
        assert {"uq_history_movie", "uq_history_episode"} <= index_names
        if revision != "base":
            assert connection.execute("SELECT telegram_id FROM users").fetchone() == (
                1234567890123,
            )
            if revision != "0001_users_titles":
                assert connection.execute(
                    "SELECT user_id FROM favorites"
                ).fetchone() == (1234567890123,)
            if revision in {"0003_history", "0004_video_cache"}:
                assert connection.execute("SELECT user_id FROM history").fetchone() == (
                    1234567890123,
                )
            if revision == "0004_video_cache":
                assert connection.execute(
                    "SELECT file_id FROM video_cache"
                ).fetchone() == ("file",)
