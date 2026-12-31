"""Create reusable video cache."""

import sqlalchemy as sa

from alembic import op

revision = "0004_video_cache"
down_revision = "0003_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "video_cache",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id"), nullable=False),
        sa.Column("season_number", sa.Integer()),
        sa.Column("episode_number", sa.Integer()),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.String(), nullable=False),
        sa.Column("file_unique_id", sa.String(), nullable=False),
        sa.Column("resolution", sa.String(), nullable=False),
        sa.Column("audio_version", sa.String(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("saved_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "(season_number IS NULL AND episode_number IS NULL) OR "
            "(season_number IS NOT NULL AND episode_number IS NOT NULL "
            "AND season_number >= 0 AND episode_number > 0)",
            name="ck_video_cache_episode",
        ),
    )
    op.create_index(
        "uq_video_cache_movie",
        "video_cache",
        ["title_id"],
        unique=True,
        sqlite_where=sa.text("season_number IS NULL"),
    )
    op.create_index(
        "uq_video_cache_episode",
        "video_cache",
        ["title_id", "season_number", "episode_number"],
        unique=True,
        sqlite_where=sa.text("season_number IS NOT NULL"),
    )
    op.create_index("ix_video_cache_source_id", "video_cache", ["source_id"])
    for action in ("INSERT", "UPDATE"):
        op.execute(
            f"CREATE TRIGGER video_cache_type_{action.lower()} "  # noqa: S608
            f"BEFORE {action} ON video_cache "
            "WHEN EXISTS (SELECT 1 FROM titles WHERE id = NEW.title_id AND "
            "((media_type = 'movie' AND NEW.season_number IS NOT NULL) OR "
            "(media_type = 'series' AND NEW.season_number IS NULL))) "
            "BEGIN SELECT RAISE(ABORT, 'title type mismatch'); END"
        )
    op.execute(
        "CREATE TRIGGER titles_cache_type_update BEFORE UPDATE OF media_type ON titles "
        "WHEN EXISTS (SELECT 1 FROM video_cache WHERE title_id = NEW.id AND "
        "((NEW.media_type = 'movie' AND season_number IS NOT NULL) OR "
        "(NEW.media_type = 'series' AND season_number IS NULL))) "
        "BEGIN SELECT RAISE(ABORT, 'title type mismatch'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER titles_cache_type_update")
    op.drop_table("video_cache")
