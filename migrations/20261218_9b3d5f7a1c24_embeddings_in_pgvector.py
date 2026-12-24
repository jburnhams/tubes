"""embeddings kept as pgvector vectors, with an HNSW index

Revision ID: 9b3d5f7a1c24
Revises: 7d2e4f6a8b10
Create Date: 2026-12-18 17:00:00.000000

"""

import struct
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from strata_python.db.vectors import Vector

# revision identifiers, used by Alembic.
revision: str = "9b3d5f7a1c24"
down_revision: str | Sequence[str] | None = "7d2e4f6a8b10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DIMENSIONS = 1024
MODEL = "bge-m3"  # the only model whose vectors are kept: the others are embedded again


def upgrade() -> None:
    """Upgrade schema: the float16 bytes become a vector(1024) column; vectors of any other model are dropped (similar.py embeds them again)."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # pgvector lives in public (created once per database by its superuser; omarchy has it). A no-op where it exists.
        op.execute("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public")
    kept = bind.execute(
        sa.text("SELECT video_id, vector, at FROM embeddings WHERE model = :m"), {"m": MODEL}
    ).fetchall()
    op.execute("DELETE FROM embeddings")
    with op.batch_alter_table("embeddings", schema=None) as batch_op:
        batch_op.drop_column("vector")
    with op.batch_alter_table("embeddings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("vector", Vector(DIMENSIONS), nullable=False))
    marker = "CAST(:v AS public.vector)" if bind.dialect.name == "postgresql" else ":v"
    insert = sa.text(f"INSERT INTO embeddings (video_id, model, vector, at) VALUES (:i, :m, {marker}, :t)")
    for video_id, blob, at in kept:
        numbers = struct.unpack("<%de" % DIMENSIONS, bytes(blob))
        bind.execute(
            insert, {"i": video_id, "m": MODEL, "v": "[" + ",".join(repr(float(x)) for x in numbers) + "]", "t": at}
        )
    op.create_index(
        "ix_embeddings_vector_hnsw",
        "embeddings",
        ["vector"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"vector": "public.vector_cosine_ops"},
    )


def downgrade() -> None:
    """Downgrade schema: the vectors are not converted back (they are embedded again)."""
    op.drop_index("ix_embeddings_vector_hnsw", table_name="embeddings", postgresql_using="hnsw")
    op.execute("DELETE FROM embeddings")
    with op.batch_alter_table("embeddings", schema=None) as batch_op:
        batch_op.drop_column("vector")
        batch_op.add_column(sa.Column("vector", sa.LargeBinary(), nullable=False))
