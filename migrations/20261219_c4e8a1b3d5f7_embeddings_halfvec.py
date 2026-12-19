"""embeddings kept as pgvector halfvec (16-bit), half the space

Revision ID: c4e8a1b3d5f7
Revises: 9b3d5f7a1c24
Create Date: 2026-12-19 06:00:00.000000

"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "c4e8a1b3d5f7"
down_revision: Union[str, Sequence[str], None] = "9b3d5f7a1c24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: on Postgres the column becomes halfvec(1024) and the index is made again for it (SQLite keeps JSON text)."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_index("ix_embeddings_vector_hnsw", table_name="embeddings", postgresql_using="hnsw")
    op.execute(
        "ALTER TABLE embeddings ALTER COLUMN vector TYPE public.halfvec(1024) USING vector::public.halfvec(1024)"
    )
    op.create_index(
        "ix_embeddings_vector_hnsw",
        "embeddings",
        ["vector"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"vector": "public.halfvec_cosine_ops"},
    )


def downgrade() -> None:
    """Downgrade schema: back to vector(1024)."""
    if op.get_bind().dialect.name != "postgresql":
        return
    op.drop_index("ix_embeddings_vector_hnsw", table_name="embeddings", postgresql_using="hnsw")
    op.execute("ALTER TABLE embeddings ALTER COLUMN vector TYPE public.vector(1024) USING vector::public.vector(1024)")
    op.create_index(
        "ix_embeddings_vector_hnsw",
        "embeddings",
        ["vector"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"vector": "public.vector_cosine_ops"},
    )
