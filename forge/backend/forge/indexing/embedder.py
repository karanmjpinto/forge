"""Ollama nomic-embed-text client — generate 768-dim embeddings via httpx.

Calls the local Ollama ``/api/embed`` endpoint (existing shared service on
port 11434) to embed code chunks and search queries using the
``nomic-embed-text`` model. Embeddings are 768-dimensional
(VAL-WORKORDER-002) and stored in the pgvector ``code_chunks.embedding``
column.

The Ollama embed API accepts a list of input strings and returns a list of
embedding vectors in the same order, enabling batched embedding for
throughput.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from forge.config import settings

logger = logging.getLogger(__name__)

# nomic-embed-text produces 768-dim vectors.
EMBED_DIMENSION = 768


class EmbeddingError(Exception):
    """Raised when the Ollama embed call fails or returns unexpected output."""


class OllamaEmbedder:
    """Thin client over Ollama's ``/api/embed`` endpoint.

    Uses httpx with a short connect timeout and a longer read timeout (the
    embed call is fast for nomic-embed-text but batched calls can take a few
    seconds). The client is stateless and safe to reuse.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 120.0,
    ) -> None:
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.model = model or settings.model_embedding
        self.timeout = timeout

    def embed(self, text: str) -> list[float]:
        """Embed a single string, returning a 768-dim vector."""
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Embed a list of strings in one Ollama call.

        Returns a list of vectors in the same order as ``texts``. Empty
        strings are embedded as empty vectors to preserve index alignment;
        callers should filter them out before calling.
        """
        if not texts:
            return []

        # Ollama's /api/embed accepts a list under "input".
        payload: dict[str, Any] = {"model": self.model, "input": texts}
        try:
            resp = httpx.post(
                f"{self.base_url}/api/embed",
                json=payload,
                timeout=httpx.Timeout(self.timeout, connect=10.0),
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"Ollama embed call failed: {exc}") from exc

        data = resp.json()
        embeddings = data.get("embeddings")
        if not embeddings or not isinstance(embeddings, list):
            raise EmbeddingError(
                f"Ollama embed returned no embeddings. Response: {str(data)[:200]}"
            )
        if len(embeddings) != len(texts):
            raise EmbeddingError(
                f"Ollama embed returned {len(embeddings)} vectors for {len(texts)} inputs"
            )
        # Validate dimensionality on the first vector.
        if embeddings and len(embeddings[0]) != EMBED_DIMENSION:
            raise EmbeddingError(
                f"Expected {EMBED_DIMENSION}-dim embeddings, got {len(embeddings[0])}"
            )
        return [list(v) for v in embeddings]
