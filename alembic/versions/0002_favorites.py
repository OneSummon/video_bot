"""Create favorite memberships."""

import sqlalchemy as sa

from alembic import op

revision = "0002_favorites"
down_revision = "0001_users_titles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "favorites",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.telegram_id"),
            nullable=False,
        ),
        sa.Column("title_id", sa.Integer(), sa.ForeignKey("titles.id"), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "title_id", name="uq_favorites_user_title"),
    )


def downgrade() -> None:
    op.drop_table("favorites")
