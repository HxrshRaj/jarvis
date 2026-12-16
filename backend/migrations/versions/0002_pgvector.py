"""pgvector embeddings and the name of the model that produced each vector

Revision ID: 0002
Revises: 0001
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, Sequence[str], None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("document_chunks", "memories")


def upgrade() -> None:
    # Existing rows were all written by the hashed embedder; they are re-embedded on first search (see knowledge.py).
    for t in TABLES:
        with op.batch_alter_table(t) as batch:
            batch.add_column(sa.Column("embedding_model", sa.String(64), nullable=False, server_default="hashed-ngram-384"))
    if op.get_bind().dialect.name != "postgresql":
        return  # SQLite keeps JSON arrays
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    for t in TABLES:
        op.execute(f"ALTER TABLE {t} ALTER COLUMN embedding TYPE vector(384) USING "
                   "CASE WHEN json_typeof(embedding) = 'array' THEN embedding::text::vector END")
    op.execute("CREATE INDEX ix_document_chunks_embedding_hnsw ON document_chunks USING hnsw (embedding vector_cosine_ops)")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_hnsw")
        for t in TABLES:
            op.execute(f"ALTER TABLE {t} ALTER COLUMN embedding TYPE json USING embedding::text::json")
    for t in TABLES:
        with op.batch_alter_table(t) as batch:
            batch.drop_column("embedding_model")
