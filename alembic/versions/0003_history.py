"""Create delivery history."""

import sqlalchemy as sa

from alembic import op

revision = "0003_history"
down_revision = "0002_favorites"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.telegram_id"),
            nullable=False,
        ),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id"), nullable=False),
        sa.Column("season_number", sa.Integer(), nullable=True),
        sa.Column("episode_number", sa.Integer(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "(season_number IS NULL AND episode_number IS NULL) OR "
            "(season_number IS NOT NULL AND episode_number IS NOT NULL "
            "AND season_number >= 0 AND episode_number > 0)",
            name="ck_history_episode",
        ),
    )
    op.create_index(
        "uq_history_movie",
        "history",
        ["user_id", "title_id"],
        unique=True,
        sqlite_where=sa.text("season_number IS NULL"),
    )
    op.create_index(
        "uq_history_episode",
        "history",
        ["user_id", "title_id", "season_number", "episode_number"],
        unique=True,
        sqlite_where=sa.text("season_number IS NOT NULL"),
    )
    for action in ("INSERT", "UPDATE"):
        op.execute(
            f"CREATE TRIGGER history_type_{action.lower()} BEFORE {action} ON history "  # noqa: S608
            "WHEN EXISTS (SELECT 1 FROM titles WHERE id = NEW.title_id AND "
            "((media_type = 'movie' AND NEW.season_number IS NOT NULL) OR "
            "(media_type = 'series' AND NEW.season_number IS NULL))) "
            "BEGIN SELECT RAISE(ABORT, 'title type mismatch'); END"
        )
    op.execute(
        "CREATE TRIGGER titles_history_type_update "
        "BEFORE UPDATE OF media_type ON titles "
        "WHEN EXISTS (SELECT 1 FROM history WHERE title_id = NEW.id AND "
        "((NEW.media_type = 'movie' AND season_number IS NOT NULL) OR "
        "(NEW.media_type = 'series' AND season_number IS NULL))) "
        "BEGIN SELECT RAISE(ABORT, 'title type mismatch'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER titles_history_type_update")
    op.drop_table("history")
