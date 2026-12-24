"""text embeddings of videos, for similar videos

Revision ID: 7d2e4f6a8b10
Revises: 5a3c7e9b1d42
Create Date: 2026-12-18 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7d2e4f6a8b10"
down_revision: str | Sequence[str] | None = "5a3c7e9b1d42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "embeddings",
        sa.Column("video_id", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=80), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("at", sa.String(length=40), nullable=False),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_embeddings")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("embeddings")
