"""whether each play was fetched ahead

Revision ID: e7a1c4d90b36
Revises: c4e8a1b3d5f7
Create Date: 2026-12-29 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7a1c4d90b36"
down_revision: str | Sequence[str] | None = "c4e8a1b3d5f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("plays", sa.Column("cached", sa.String(length=8), nullable=True))


def downgrade() -> None:
    op.drop_column("plays", "cached")
