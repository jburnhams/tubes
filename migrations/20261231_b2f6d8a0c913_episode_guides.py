"""episode guides: a programme's episodes, their videos and what sources say of them

Revision ID: b2f6d8a0c913
Revises: e7a1c4d90b36
Create Date: 2026-12-31 22:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b2f6d8a0c913"
down_revision: str | Sequence[str] | None = "e7a1c4d90b36"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("episode_guides", "episodes", "episode_videos", "episode_sources", "episode_fields", "episode_facts")


def key(name: str, length: int) -> sa.Column[str]:
    return sa.Column(name, sa.String(length), nullable=False)


def upgrade() -> None:
    op.create_table(
        "episode_guides",
        key("channel_id", 64),
        sa.Column("also", sa.Text(), server_default="[]", nullable=False),
        sa.PrimaryKeyConstraint("channel_id", name=op.f("pk_episode_guides")),
    )
    op.create_table(
        "episodes",
        key("id", 96),
        key("channel_id", 64),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("aliases", sa.Text(), server_default="[]", nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_episodes")),
    )
    op.create_index("ix_episodes_channel", "episodes", ["channel_id", "season", "number"])
    op.create_table(
        "episode_videos",
        key("episode_id", 96),
        key("video_id", 64),
        sa.PrimaryKeyConstraint("episode_id", "video_id", name=op.f("pk_episode_videos")),
    )
    op.create_index("ix_episode_videos_video", "episode_videos", ["video_id"])
    op.create_table(
        "episode_sources",
        key("channel_id", 64),
        key("key", 32),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("rank", sa.Integer(), server_default="0", nullable=False),
        sa.Column("loaded", sa.String(40), nullable=True),
        sa.PrimaryKeyConstraint("channel_id", "key", name=op.f("pk_episode_sources")),
    )
    op.create_table(
        "episode_fields",
        key("channel_id", 64),
        key("source", 32),
        key("field", 32),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(8), server_default="text", nullable=False),
        sa.Column("filter", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("headline", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("rank", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("channel_id", "source", "field", name=op.f("pk_episode_fields")),
    )
    op.create_table(
        "episode_facts",
        key("episode_id", 96),
        key("source", 32),
        key("field", 32),
        sa.Column("rank", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("episode_id", "source", "field", "rank", name=op.f("pk_episode_facts")),
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
