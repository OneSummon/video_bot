"""Create durable download job checkpoints."""

import sqlalchemy as sa

from alembic import op

revision = "0005_download_jobs"
down_revision = "0004_video_cache"
branch_labels = None
depends_on = None


def upgrade() -> None:
    active = (
        "'SEARCHING','FETCHING_METADATA','DOWNLOADING',"
        "'VALIDATING','REMUXING','UPLOADING'"
    )
    statuses = (
        "'PENDING','SEARCHING','FETCHING_METADATA','DOWNLOADING',"
        "'VALIDATING','REMUXING','UPLOADING','COMPLETED','FAILED',"
        "'CANCELLED','DELIVERY_UNKNOWN'"
    )
    op.create_table(
        "download_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.telegram_id"),
            nullable=False,
        ),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id"), nullable=False),
        sa.Column("season_number", sa.Integer()),
        sa.Column("episode_number", sa.Integer()),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("active_slot", sa.Integer()),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("tried_releases", sa.JSON(), nullable=False),
        sa.Column("torrent_identity", sa.String()),
        sa.Column("workspace", sa.String()),
        sa.Column("source_path", sa.String()),
        sa.Column("output_path", sa.String()),
        sa.Column("progress_message_id", sa.BigInteger()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime()),
        sa.Column("deadline_at", sa.DateTime()),
        sa.Column("send_deadline_at", sa.DateTime()),
        sa.Column("cancel_requested_at", sa.DateTime()),
        sa.Column("unknown_at", sa.DateTime()),
        sa.Column("prompt_sent_at", sa.DateTime()),
        sa.Column("cleanup_pending", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String()),
        sa.CheckConstraint(
            "(season_number IS NULL AND episode_number IS NULL) OR "
            "(season_number IS NOT NULL AND episode_number IS NOT NULL "
            "AND season_number >= 0 AND episode_number > 0)",
            name="ck_jobs_episode",
        ),
        sa.CheckConstraint(f"status IN ({statuses})", name="ck_jobs_status"),
        sa.CheckConstraint(
            f"(status IN ({active}) AND active_slot IS NOT NULL "
            "AND active_slot = 1) OR "
            f"(status NOT IN ({active}) AND active_slot IS NULL)",
            name="ck_jobs_active_slot",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_jobs_attempt_count"),
        sa.UniqueConstraint("active_slot", name="uq_jobs_active_slot"),
    )
    for action in ("INSERT", "UPDATE"):
        op.execute(
            f"CREATE TRIGGER jobs_type_{action.lower()} "  # noqa: S608
            f"BEFORE {action} ON download_jobs "
            "WHEN EXISTS (SELECT 1 FROM titles WHERE id = NEW.title_id AND "
            "((media_type = 'movie' AND NEW.season_number IS NOT NULL) OR "
            "(media_type = 'series' AND NEW.season_number IS NULL))) "
            "BEGIN SELECT RAISE(ABORT, 'title type mismatch'); END"
        )
    op.execute(
        "CREATE TRIGGER titles_jobs_type_update BEFORE UPDATE OF media_type ON titles "
        "WHEN EXISTS (SELECT 1 FROM download_jobs WHERE title_id = NEW.id AND "
        "((NEW.media_type = 'movie' AND season_number IS NOT NULL) OR "
        "(NEW.media_type = 'series' AND season_number IS NULL))) "
        "BEGIN SELECT RAISE(ABORT, 'title type mismatch'); END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER titles_jobs_type_update")
    op.drop_table("download_jobs")
