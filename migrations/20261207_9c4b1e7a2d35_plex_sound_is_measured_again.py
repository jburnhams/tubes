"""plex sound is measured again

Revision ID: 9c4b1e7a2d35
Revises: 2adec9a11ff9
Create Date: 2026-12-07 20:50:00.000000

A Plex file's sound is now mixed, levelled and compressed as it is converted (fetcher.sound), so the figures kept for its copies, which
outlive them, describe sound that will not be made again: forget them all, and each copy is measured afresh.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9c4b1e7a2d35'
down_revision: Union[str, Sequence[str], None] = '2adec9a11ff9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    loudness = sa.table('loudness', sa.column('video_id', sa.String))
    op.execute(loudness.delete().where(loudness.c.video_id.like('plex-%')))


def downgrade() -> None:
    """Downgrade schema."""
    # The forgotten figures are measured again when next asked for.
