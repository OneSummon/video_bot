"""Create user identities and title metadata.

Revision ID: 0001_users_titles
Revises:
"""

import sqlalchemy as sa

from alembic import op

revision = "0001_users_titles"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("telegram_id"),
    )
    op.create_table(
        "titles",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("tmdb_id", sa.Integer(), nullable=False),
        sa.Column("media_type", sa.String(), nullable=False),
        sa.Column("localized_title", sa.String(), nullable=True),
        sa.Column("original_title", sa.String(), nullable=True),
        sa.Column("release_year", sa.Integer(), nullable=True),
        sa.Column("poster_path", sa.String(), nullable=True),
        sa.Column("metadata_updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "media_type IN ('movie', 'series')", name="ck_titles_media_type"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tmdb_id", "media_type", name="uq_titles_tmdb_media"),
    )


def downgrade() -> None:
    op.drop_table("titles")
    op.drop_table("users")
