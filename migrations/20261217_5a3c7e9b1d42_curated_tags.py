"""curated tags: types, values, aliases and the tags on videos and channels

Revision ID: 5a3c7e9b1d42
Revises: 08da6c27f131
Create Date: 2026-12-17 08:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5a3c7e9b1d42"
down_revision: str | Sequence[str] | None = "08da6c27f131"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "tag_types",
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("colour", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rank", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("slug", name=op.f("pk_tag_types")),
    )
    op.create_table(
        "tag_values",
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("type", "key", name=op.f("pk_tag_values")),
    )
    op.create_table(
        "tag_aliases",
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("alias", sa.String(length=200), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("type", "alias", name=op.f("pk_tag_aliases")),
    )
    op.create_table(
        "item_tags",
        sa.Column("owner", sa.String(length=8), nullable=False),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("source", sa.String(length=16), server_default="person", nullable=False),
        sa.PrimaryKeyConstraint("owner", "owner_id", "type", "key", name=op.f("pk_item_tags")),
    )
    with op.batch_alter_table("item_tags", schema=None) as batch_op:
        batch_op.create_index("ix_item_tags_value", ["type", "key"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("item_tags", schema=None) as batch_op:
        batch_op.drop_index("ix_item_tags_value")
    op.drop_table("item_tags")
    op.drop_table("tag_aliases")
    op.drop_table("tag_values")
    op.drop_table("tag_types")
