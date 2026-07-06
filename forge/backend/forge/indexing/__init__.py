"""Codebase indexing package — tree-sitter semantic chunker + pgvector store.

The indexer parses source files via tree-sitter, extracts semantic chunks
(functions, classes, methods, modules), embeds them via Ollama
``nomic-embed-text`` (768-dim), and stores them in the pgvector
``code_chunks`` table for cosine-similarity semantic search.

Modules:
- ``chunker``  — tree-sitter parsing + semantic chunk extraction (multi-language)
- ``embedder`` — Ollama nomic-embed-text client (httpx, batched)
- ``indexer``  — orchestrator: walk repo, parse, chunk, embed, idempotent store
- ``progress`` — in-memory progress tracker (observable via API)

Idempotent re-indexing (VAL-WORKORDER-010): the unique
``(repo_path, file_path, symbol_name, start_line)`` index upserts chunks on
re-runs so no duplicates accumulate.
"""

from __future__ import annotations

from forge.indexing.chunker import Chunk, extract_chunks
from forge.indexing.embedder import OllamaEmbedder
from forge.indexing.indexer import index_repository
from forge.indexing.progress import IndexProgress, index_progress, progress_snapshot

__all__ = [
    "Chunk",
    "IndexProgress",
    "OllamaEmbedder",
    "extract_chunks",
    "index_progress",
    "index_repository",
    "progress_snapshot",
]
