"""Store video display dimensions for safe reuse."""

import sqlalchemy as sa

from alembic import op

revision = "0006_video_dimensions"
down_revision = "0005_download_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("video_cache", sa.Column("video_width", sa.Integer(), nullable=True))
    op.add_column("video_cache", sa.Column("video_height", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("video_cache", "video_height")
    op.drop_column("video_cache", "video_width")
