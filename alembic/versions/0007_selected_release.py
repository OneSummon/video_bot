"""Persist a requester's selected release for a queued job."""

import sqlalchemy as sa

from alembic import op

revision = "0007_selected_release"
down_revision = "0006_video_dimensions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "download_jobs", sa.Column("selected_release", sa.String(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("download_jobs", "selected_release")
