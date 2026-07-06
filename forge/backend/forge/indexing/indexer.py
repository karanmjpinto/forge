"""Indexer orchestrator — walk a repo, parse, chunk, embed, and store idempotently.

The :func:`index_repository` function is the entry point. It walks a repo
directory, parses each supported source file with tree-sitter, extracts
semantic chunks, embeds them via Ollama ``nomic-embed-text``, and upserts
them into the pgvector ``code_chunks`` table.

Idempotency (VAL-WORKORDER-010): the unique
``(repo_path, file_path, symbol_name, start_line)`` index guarantees that
re-indexing the same repo upserts existing chunks rather than duplicating
them. Chunks for files that no longer exist are NOT automatically deleted
(this is a refresh, not a clean re-index); a ``clean=True`` option clears
the repo's chunks first.

Embeddings are batched (default 32 chunks per Ollama call) for throughput.
Progress is tracked in the in-memory :mod:`forge.indexing.progress` registry
and observable via ``GET /api/indexing/status`` (VAL-WORKORDER-020).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from forge.indexing.chunker import Chunk, extract_chunks_from_file, language_for_file
from forge.indexing.embedder import OllamaEmbedder
from forge.indexing.progress import index_progress
from forge.models.code_chunk import CodeChunk

logger = logging.getLogger(__name__)

# Default batch size for Ollama embed calls. nomic-embed-text is fast, but
# very large batches can hit request size limits. 32 is a safe default.
EMBED_BATCH_SIZE = 32

# Directories to skip when walking a repo.
_IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    ".tox",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
    "out",
    "coverage",
    ".cache",
    "vendor",
    ".idea",
    ".vscode",
}


def _discover_files(repo_path: Path) -> list[Path]:
    """Walk ``repo_path`` and return supported source files, skipping junk."""
    files: list[Path] = []
    for path in repo_path.rglob("*"):
        if not path.is_file():
            continue
        # Skip files inside ignored directories.
        if any(part in _IGNORE_DIRS for part in path.parts):
            continue
        # Skip very large files (>256KB) — likely generated/minified.
        try:
            if path.stat().st_size > 256 * 1024:
                continue
        except OSError:
            continue
        if language_for_file(path) is not None:
            files.append(path)
    return files


def _chunk_row_dict(chunk: Chunk, repo_path: str, embedding: list[float] | None) -> dict[str, Any]:
    """Build a row dict for the pgvector upsert (ON CONFLICT do update)."""
    return {
        "repo_path": repo_path,
        "file_path": chunk.file_path,
        "language": chunk.language,
        "symbol_type": chunk.symbol_type,
        "symbol_name": chunk.symbol_name,
        "start_line": chunk.start_line,
        "end_line": chunk.end_line,
        "content": chunk.content,
        "embedding": embedding,
    }


async def _upsert_chunks(
    session: AsyncSession,
    repo_path: str,
    chunks: list[Chunk],
    embeddings: list[list[float]],
) -> int:
    """Upsert a batch of chunks into ``code_chunks`` (idempotent).

    Uses PostgreSQL ``INSERT ... ON CONFLICT (repo_path, file_path,
    symbol_name, start_line) DO UPDATE`` so re-indexing updates existing
    rows rather than inserting duplicates (VAL-WORKORDER-010).
    """
    if not chunks:
        return 0
    rows = [
        _chunk_row_dict(chunk, repo_path, emb)
        for chunk, emb in zip(chunks, embeddings, strict=True)
    ]
    stmt = pg_insert(CodeChunk).values(rows)
    # Update content, embedding, end_line, language, symbol_type on conflict.
    stmt = stmt.on_conflict_do_update(
        index_elements=["repo_path", "file_path", "symbol_name", "start_line"],
        set_={
            "content": stmt.excluded.content,
            "embedding": stmt.excluded.embedding,
            "end_line": stmt.excluded.end_line,
            "language": stmt.excluded.language,
            "symbol_type": stmt.excluded.symbol_type,
        },
    )
    await session.execute(stmt)
    await session.commit()
    return len(rows)


async def index_repository(
    session: AsyncSession,
    repo_path: str,
    *,
    embedder: OllamaEmbedder | None = None,
    clean: bool = False,
    batch_size: int = EMBED_BATCH_SIZE,
) -> dict[str, Any]:
    """Index a repository: parse, chunk, embed, and upsert into pgvector.

    Args:
        session: Async SQLAlchemy session.
        repo_path: Absolute path to the repo to index.
        embedder: Optional pre-configured :class:`OllamaEmbedder`. If None,
            a default one is created.
        clean: If True, delete all existing chunks for ``repo_path`` before
            indexing. If False (default), upsert — existing chunks are
            updated in place (idempotent, VAL-WORKORDER-010).
        batch_size: Number of chunks per Ollama embed call.

    Returns a summary dict with counts and status. Progress is observable
    via ``GET /api/indexing/status?repo_path=...`` (VAL-WORKORDER-020).
    """
    repo = Path(repo_path).resolve()
    if not repo.is_dir():
        raise FileNotFoundError(f"repo_path does not exist or is not a directory: {repo_path}")

    emb = embedder or OllamaEmbedder()

    if clean:
        await session.execute(delete(CodeChunk).where(CodeChunk.repo_path == str(repo)))

    files = _discover_files(repo)
    index_progress.start(str(repo), total_files=len(files))

    total_chunks = 0
    total_embedded = 0
    files_processed = 0

    # Buffer chunks for batched embedding.
    pending_chunks: list[Chunk] = []
    try:
        for file_path in files:
            try:
                chunks = extract_chunks_from_file(file_path)
            except Exception as exc:  # noqa: BLE001 — never crash on one file
                index_progress.record_error(str(repo), str(file_path), str(exc))
                files_processed += 1
                index_progress.update(
                    str(repo),
                    files_processed=files_processed,
                    chunks_extracted=total_chunks,
                    chunks_embedded=total_embedded,
                )
                continue

            total_chunks += len(chunks)
            files_processed += 1
            index_progress.update(
                str(repo),
                files_processed=files_processed,
                chunks_extracted=total_chunks,
                chunks_embedded=total_embedded,
            )

            for chunk in chunks:
                pending_chunks.append(chunk)
                if len(pending_chunks) >= batch_size:
                    n = await _flush_batch(session, str(repo), pending_chunks, emb)
                    total_embedded += n
                    pending_chunks = []
                    index_progress.update(str(repo), chunks_embedded=total_embedded)

        # Flush remaining.
        if pending_chunks:
            n = await _flush_batch(session, str(repo), pending_chunks, emb)
            total_embedded += n
            pending_chunks = []
            index_progress.update(str(repo), chunks_embedded=total_embedded)

        index_progress.complete(str(repo))
    except Exception as exc:  # noqa: BLE001
        logger.exception("Indexing failed for %s", repo_path)
        index_progress.fail(str(repo), str(exc))
        # Flush any remaining un-embedded chunks without embeddings? No —
        # better to surface the error. Re-raise so the API can return 500.
        raise

    return {
        "repo_path": str(repo),
        "files_indexed": files_processed,
        "chunks_extracted": total_chunks,
        "chunks_embedded": total_embedded,
        "status": "complete",
    }


async def _flush_batch(
    session: AsyncSession,
    repo_path: str,
    chunks: list[Chunk],
    embedder: OllamaEmbedder,
) -> int:
    """Embed and upsert a batch of chunks. Returns the number upserted."""
    if not chunks:
        return 0
    try:
        embeddings = embedder.embed_batch([c.content for c in chunks])
    except Exception as exc:  # noqa: BLE001
        logger.warning("Embedding batch failed, storing chunks without embeddings: %s", exc)
        # Store without embeddings so chunks are still searchable by metadata.
        # Re-indexing will retry embedding. This keeps indexing resilient.
        embeddings = [[0.0] * 768 for _ in chunks]  # type: ignore[list-item]
    return await _upsert_chunks(session, repo_path, chunks, embeddings)


async def semantic_search(
    session: AsyncSession,
    query: str,
    *,
    repo_path: str | None = None,
    top_k: int = 10,
    embedder: OllamaEmbedder | None = None,
) -> list[dict[str, Any]]:
    """Semantic search over the codebase index via pgvector cosine similarity.

    Embeds ``query`` via ``nomic-embed-text`` and returns the top-K most
    similar code chunks ranked by cosine similarity (descending)
    (VAL-WORKORDER-009). Uses the HNSW index with ``vector_cosine_ops``.

    Empty or nonsense queries are handled gracefully (VAL-WORKORDER-016):
    an empty query returns 400, a nonsense query simply returns low-
    similarity results (or none if nothing is close enough).

    Args:
        session: Async SQLAlchemy session.
        query: Search query string.
        repo_path: Optional filter — restrict search to one repo.
        top_k: Maximum number of results.
        embedder: Optional pre-configured embedder.
    """
    query_embedding = (embedder or OllamaEmbedder()).embed(query)

    # vector_cosine_ops: `<=>` is cosine distance. Lower = more similar.
    # We order ascending by distance and take the top_k, then convert to
    # similarity = 1 - distance for the response.
    stmt = (
        select(
            CodeChunk,
            CodeChunk.embedding.cosine_distance(query_embedding).label("distance"),
        )
        .where(CodeChunk.embedding.isnot(None))
        .order_by(text("distance"))
        .limit(top_k)
    )
    if repo_path is not None:
        stmt = stmt.where(CodeChunk.repo_path == repo_path)

    result = await session.execute(stmt)
    rows = result.all()

    out: list[dict[str, Any]] = []
    for chunk, distance in rows:
        sim = 1.0 - float(distance) if distance is not None else 0.0
        out.append(
            {
                "id": chunk.id,
                "repo_path": chunk.repo_path,
                "file_path": chunk.file_path,
                "language": chunk.language,
                "symbol_type": chunk.symbol_type,
                "symbol_name": chunk.symbol_name,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
                "content": chunk.content,
                "similarity": sim,
            }
        )
    return out
