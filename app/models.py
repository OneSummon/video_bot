"""Durable user identity and title metadata."""

from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.database import Base
from app.job_states import JobStatus

MediaType = Literal["movie", "series"]


class UTCDateTime(TypeDecorator[datetime]):
    """Persist UTC in SQLite and return timezone-aware values."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("datetime must be timezone-aware")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


class User(Base):
    __tablename__ = "users"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class Title(Base):
    __tablename__ = "titles"
    __table_args__ = (
        UniqueConstraint("tmdb_id", "media_type", name="uq_titles_tmdb_media"),
        CheckConstraint(
            "media_type IN ('movie', 'series')", name="ck_titles_media_type"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tmdb_id: Mapped[int] = mapped_column(Integer, nullable=False)
    media_type: Mapped[str] = mapped_column(String, nullable=False)
    localized_title: Mapped[str | None] = mapped_column(String, nullable=True)
    original_title: Mapped[str | None] = mapped_column(String, nullable=True)
    release_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    poster_path: Mapped[str | None] = mapped_column(String, nullable=True)
    metadata_updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class Favorite(Base):
    __tablename__ = "favorites"
    __table_args__ = (
        UniqueConstraint("user_id", "title_id", name="uq_favorites_user_title"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.telegram_id"), nullable=False
    )
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id"), nullable=False)
    added_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


_EPISODE_CHECK = (
    "(season_number IS NULL AND episode_number IS NULL) OR "
    "(season_number IS NOT NULL AND episode_number IS NOT NULL "
    "AND season_number >= 0 AND episode_number > 0)"
)


class History(Base):
    __tablename__ = "history"
    __table_args__ = (
        CheckConstraint(_EPISODE_CHECK, name="ck_history_episode"),
        Index(
            "uq_history_movie",
            "user_id",
            "title_id",
            unique=True,
            sqlite_where=text("season_number IS NULL"),
        ),
        Index(
            "uq_history_episode",
            "user_id",
            "title_id",
            "season_number",
            "episode_number",
            unique=True,
            sqlite_where=text("season_number IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.telegram_id"), nullable=False
    )
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id"), nullable=False)
    season_number: Mapped[int | None] = mapped_column(Integer)
    episode_number: Mapped[int | None] = mapped_column(Integer)
    delivered_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class VideoCache(Base):
    __tablename__ = "video_cache"
    __table_args__ = (
        CheckConstraint(_EPISODE_CHECK, name="ck_video_cache_episode"),
        Index(
            "uq_video_cache_movie",
            "title_id",
            unique=True,
            sqlite_where=text("season_number IS NULL"),
        ),
        Index(
            "uq_video_cache_episode",
            "title_id",
            "season_number",
            "episode_number",
            unique=True,
            sqlite_where=text("season_number IS NOT NULL"),
        ),
        Index("ix_video_cache_source_id", "source_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id"), nullable=False)
    season_number: Mapped[int | None] = mapped_column(Integer)
    episode_number: Mapped[int | None] = mapped_column(Integer)
    source_id: Mapped[int] = mapped_column(Integer, nullable=False)
    file_id: Mapped[str] = mapped_column(String, nullable=False)
    file_unique_id: Mapped[str] = mapped_column(String, nullable=False)
    resolution: Mapped[str] = mapped_column(String, nullable=False)
    video_width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    video_height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    audio_version: Mapped[str] = mapped_column(String, nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    saved_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


_ACTIVE_STATUSES = (
    "'SEARCHING','FETCHING_METADATA','DOWNLOADING','VALIDATING','REMUXING','UPLOADING'"
)


class DownloadJob(Base):
    __tablename__ = "download_jobs"
    __table_args__ = (
        CheckConstraint(_EPISODE_CHECK, name="ck_jobs_episode"),
        CheckConstraint(
            "status IN (" + ",".join(f"'{status.value}'" for status in JobStatus) + ")",
            name="ck_jobs_status",
        ),
        CheckConstraint(
            f"(status IN ({_ACTIVE_STATUSES}) AND active_slot IS NOT NULL "
            "AND active_slot = 1) OR "
            f"(status NOT IN ({_ACTIVE_STATUSES}) AND active_slot IS NULL)",
            name="ck_jobs_active_slot",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_jobs_attempt_count"),
        UniqueConstraint("active_slot", name="uq_jobs_active_slot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.telegram_id"), nullable=False
    )
    title_id: Mapped[int] = mapped_column(ForeignKey("titles.id"), nullable=False)
    season_number: Mapped[int | None] = mapped_column(Integer)
    episode_number: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, nullable=False)
    active_slot: Mapped[int | None] = mapped_column(Integer)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tried_releases: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    selected_release: Mapped[str | None] = mapped_column(String)
    torrent_identity: Mapped[str | None] = mapped_column(String)
    workspace: Mapped[str | None] = mapped_column(String)
    source_path: Mapped[str | None] = mapped_column(String)
    output_path: Mapped[str | None] = mapped_column(String)
    progress_message_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    send_deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    cancel_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    unknown_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    prompt_sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    cleanup_pending: Mapped[bool] = mapped_column(nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String)
