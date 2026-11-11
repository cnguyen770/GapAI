"""posting metadata, chunk settings and full-text search

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import TSVECTOR

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("postings", sa.Column("company", sa.Text(), nullable=True))
    op.add_column("postings", sa.Column("title", sa.Text(), nullable=True))
    op.add_column("postings", sa.Column("external_id", sa.Text(), nullable=True))
    op.create_unique_constraint("uq_postings_external_id", "postings", ["external_id"])

    op.add_column("chunks", sa.Column("chunk_size", sa.Integer(), nullable=True))
    op.add_column("chunks", sa.Column("chunk_overlap", sa.Integer(), nullable=True))
    op.add_column(
        "chunks",
        sa.Column(
            "text_search",
            TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
            nullable=False,
        ),
    )
    op.create_index("ix_chunks_text_search", "chunks", ["text_search"], postgresql_using="gin")


def downgrade() -> None:
    op.drop_index("ix_chunks_text_search", table_name="chunks")
    op.drop_column("chunks", "text_search")
    op.drop_column("chunks", "chunk_overlap")
    op.drop_column("chunks", "chunk_size")
    op.drop_constraint("uq_postings_external_id", "postings", type_="unique")
    op.drop_column("postings", "external_id")
    op.drop_column("postings", "title")
    op.drop_column("postings", "company")
