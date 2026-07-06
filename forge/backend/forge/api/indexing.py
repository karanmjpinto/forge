"""Codebase indexing API — tree-sitter indexer + pgvector semantic search.

Endpoints (VAL-WORKORDER-001/002/009/010/016/019/020):
- POST /api/indexing        — trigger indexing of a repo path (sync)
- GET  /api/indexing/status — observe indexing progress (in_progress / complete)
- POST /api/search          — semantic search via pgvector cosine similarity
- GET  /api/indexing/languages — list supported tree-sitter languages

Indexing parses source files with tree-sitter, extracts semantic chunks
(functions, classes, methods, modules), embeds them via Ollama
``nomic-embed-text`` (768-dim), and upserts them into the pgvector
``code_chunks`` table. Re-indexing is idempotent (no duplicates).

Semantic search embeds the query and returns the top-K most similar chunks
ranked by cosine similarity (descending). Empty queries return 422; nonsense
queries return low-similarity results (or none) without crashing.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID  # noqa: F401  (kept for parity with other routers)

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db import get_session
from forge.indexing.chunker import supported_languages
from forge.indexing.embedder import EmbeddingError
from forge.indexing.indexer import index_repository, semantic_search
from forge.indexing.progress import progress_snapshot

router = APIRouter(prefix="/api", tags=["indexing"])


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class IndexRequest(BaseModel):
    """POST /api/indexing request body."""

    repo_path: str = Field(..., description="Absolute path to the repo to index")
    clean: bool = Field(
        default=False,
        description="If true, delete existing chunks for this repo before indexing",
    )
    batch_size: int = Field(default=32, ge=1, le=256, description="Chunks per embed call")


class IndexResponse(BaseModel):
    """POST /api/indexing response."""

    repo_path: str
    files_indexed: int
    chunks_extracted: int
    chunks_embedded: int
    status: str


class SearchRequest(BaseModel):
    """POST /api/search request body."""

    query: str = Field(..., description="Natural-language search query")
    repo_path: str | None = Field(default=None, description="Restrict search to one repo")
    top_k: int = Field(default=10, ge=1, le=100, description="Max results")


class SearchHit(BaseModel):
    """A single semantic search result."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    repo_path: str
    file_path: str
    language: str | None = None
    symbol_type: str | None = None
    symbol_name: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    content: str
    similarity: float


class SearchResponse(BaseModel):
    """POST /api/search response."""

    query: str
    results: list[SearchHit]
    total: int


class StatusResponse(BaseModel):
    """GET /api/indexing/status response (single repo)."""

    repo_path: str
    status: str
    total_files: int
    files_processed: int
    chunks_extracted: int
    chunks_embedded: int
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    last_error_file: str | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)


class LanguagesResponse(BaseModel):
    """GET /api/indexing/languages response."""

    languages: list[str]


# ---------------------------------------------------------------------------
# POST /api/indexing — trigger indexing
# ---------------------------------------------------------------------------


@router.post(
    "/indexing",
    response_model=IndexResponse,
    status_code=status.HTTP_200_OK,
    summary="Index a repository with tree-sitter and store embeddings in pgvector",
)
async def trigger_indexing(
    payload: IndexRequest,
    session: AsyncSession = Depends(get_session),
) -> IndexResponse:
    """Trigger synchronous indexing of ``repo_path``.

    Parses every supported source file with tree-sitter, extracts semantic
    chunks (functions, classes, methods, modules), embeds them via Ollama
    ``nomic-embed-text`` (768-dim), and upserts them into the ``code_chunks``
    pgvector table (VAL-WORKORDER-001, VAL-WORKORDER-002).

    Re-indexing is idempotent — the unique
    ``(repo_path, file_path, symbol_name, start_line)`` index upserts
    existing rows so no duplicates accumulate (VAL-WORKORDER-010).
    Progress is observable via ``GET /api/indexing/status``
    (VAL-WORKORDER-020).
    """
    from pathlib import Path

    repo = Path(payload.repo_path)
    if not repo.is_absolute():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="repo_path must be an absolute path",
        )
    if not repo.is_dir():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"repo_path does not exist or is not a directory: {payload.repo_path}",
        )

    try:
        result = await index_repository(
            session,
            payload.repo_path,
            clean=payload.clean,
            batch_size=payload.batch_size,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except EmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_502,
            detail=f"Embedding service error: {exc}",
        ) from exc
    return IndexResponse(**result)


# ---------------------------------------------------------------------------
# GET /api/indexing/status — observe progress
# ---------------------------------------------------------------------------


@router.get(
    "/indexing/status",
    response_model=StatusResponse | list[StatusResponse],
    summary="Observe indexing progress (VAL-WORKORDER-020)",
)
async def indexing_status(
    repo_path: str | None = Query(default=None, description="Filter to one repo"),
) -> StatusResponse | list[StatusResponse]:
    """Return indexing progress for one repo (if ``repo_path`` given) or all.

    The ``repo_path`` is resolved (symlinks expanded) before lookup so that
    callers can pass either the original or the resolved path. A repo that
    has never been indexed returns 404 (so callers can distinguish "never
    indexed" from "in progress").
    """
    from pathlib import Path

    snap = progress_snapshot(repo_path)
    if snap is None and repo_path is not None:
        # Try the resolved path (e.g. /tmp -> /private/tmp on macOS).
        resolved = str(Path(repo_path).resolve())
        snap = progress_snapshot(resolved)
    if snap is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no indexing record for repo_path={repo_path}",
        )
    if isinstance(snap, list):
        return [StatusResponse(**e) for e in snap]
    return StatusResponse(**snap)


# ---------------------------------------------------------------------------
# GET /api/indexing/languages — list supported languages
# ---------------------------------------------------------------------------


@router.get(
    "/indexing/languages",
    response_model=LanguagesResponse,
    summary="List tree-sitter languages supported by the indexer",
)
async def indexing_languages() -> LanguagesResponse:
    """Return the list of languages the chunker can parse
    (VAL-WORKORDER-019)."""
    return LanguagesResponse(languages=supported_languages())


# ---------------------------------------------------------------------------
# POST /api/search — semantic search via pgvector cosine similarity
# ---------------------------------------------------------------------------


@router.post(
    "/search",
    response_model=SearchResponse,
    status_code=status.HTTP_200_OK,
    summary="Semantic search over the codebase index (VAL-WORKORDER-009)",
)
async def search_codebase(
    payload: SearchRequest,
    session: AsyncSession = Depends(get_session),
) -> SearchResponse:
    """Embed ``query`` via ``nomic-embed-text`` and return the top-K most
    similar code chunks ranked by cosine similarity (descending).

    Empty queries return 422 (VAL-WORKORDER-016). Nonsense queries return
    low-similarity results (or none) without crashing.
    """
    query = payload.query
    if not query or not query.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="query must not be empty",
        )
    try:
        hits = await semantic_search(
            session,
            query,
            repo_path=payload.repo_path,
            top_k=payload.top_k,
        )
    except EmbeddingError as exc:
        raise HTTPException(
            status_code=status.HTTP_502,
            detail=f"Embedding service error: {exc}",
        ) from exc
    return SearchResponse(
        query=query,
        results=[SearchHit(**h) for h in hits],
        total=len(hits),
    )
