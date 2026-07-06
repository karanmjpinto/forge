"""CodeChunk ORM model — maps to the ``code_chunks`` table.

The ``code_chunks`` table stores semantic chunks extracted from source files
by the tree-sitter codebase indexer (M3). Each chunk is a function, class,
method, or module-level block, embedded via Ollama ``nomic-embed-text``
(768-dim) and stored as a pgvector ``vector(768)`` column for cosine
similarity semantic search.

The table is created by ``docker/postgres/init.sql``; this model only maps
the existing columns for ORM access. The HNSW index on ``embedding`` using
``vector_cosine_ops`` enables fast approximate nearest-neighbour search
(VAL-WORKORDER-009).
"""

from __future__ import annotations

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class CodeChunk(Base):
    """A semantic code chunk extracted by the tree-sitter indexer.

    Re-indexing is idempotent (VAL-WORKORDER-010): the unique
    ``(repo_path, file_path, symbol_name, start_line)`` index is used to
    upsert chunks on re-runs so no duplicates accumulate.
    """

    __tablename__ = "code_chunks"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
        server_default=text("nextval('code_chunks_id_seq')"),
    )
    repo_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String, nullable=True)
    symbol_type: Mapped[str | None] = mapped_column(String, nullable=True)
    symbol_name: Mapped[str | None] = mapped_column(String, nullable=True)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # nomic-embed-text produces 768-dim vectors (VAL-WORKORDER-002).
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(768), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # Idempotency: a unique chunk is identified by its location within a
        # repo. Re-indexing the same file upserts on this key so duplicates
        # never accumulate (VAL-WORKORDER-010).
        Index(
            "code_chunks_idempotency_idx",
            "repo_path",
            "file_path",
            "symbol_name",
            "start_line",
            unique=True,
        ),
    )
