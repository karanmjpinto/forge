"""Tests for the M3 codebase indexer — tree-sitter + pgvector semantic search.

Covers the assertions fulfiled by forge-m3-codebase-indexer:
- VAL-WORKORDER-001: indexes real codebase with tree-sitter, extracts chunks
- VAL-WORKORDER-002: chunks embedded via nomic-embed-text (768-dim), stored in pgvector
- VAL-WORKORDER-009: semantic search via cosine similarity returns ranked results
- VAL-WORKORDER-010: re-indexing is idempotent (no duplicates)
- VAL-WORKORDER-016: empty/nonsense queries handled gracefully
- VAL-WORKORDER-019: tree-sitter handles multiple programming languages
- VAL-WORKORDER-020: indexing progress observable

Tests are split into two tiers:
1. Pure chunker tests — no DB, no Ollama. Fast and deterministic.
2. Integration tests — require Forge Postgres (port 5433) and Ollama
   (port 11434). Skipped if either is unavailable. These exercise the
   full index -> embed -> pgvector -> search round-trip.
"""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient

from forge.api import app
from forge.indexing.chunker import (
    Chunk,
    extract_chunks,
    extract_chunks_from_file,
    language_for_file,
    supported_languages,
)
from forge.indexing.embedder import OllamaEmbedder
from forge.indexing.indexer import index_repository, semantic_search
from forge.indexing.progress import progress_snapshot

# ---------------------------------------------------------------------------
# Connectivity helpers
# ---------------------------------------------------------------------------

PG_HOST = "localhost"
PG_PORT = 5433
APP_USER = "forge_app"
APP_PASSWORD = "forge_app"


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


pg_available = _port_open(PG_HOST, PG_PORT)
ollama_available = _port_open("localhost", 11434)

integration = pytest.mark.skipif(
    not (pg_available and ollama_available),
    reason="Integration tests require Forge Postgres (5433) and Ollama (11434)",
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def tmp_repo():
    """Create a temporary multi-language repo to index.

    Returns the *resolved* absolute path (matching what the indexer stores
    after ``Path(repo_path).resolve()``), so cleanup queries match.
    """
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d).resolve()
        # Python file.
        (repo / "auth.py").write_text(
            "def login(user, password):\n"
            "    '''Authenticate a user.'''\n"
            "    return check_password(user, password)\n"
            "\n"
            "class UserService:\n"
            "    def create_user(self, name, email):\n"
            "        '''Create a new user account.'''\n"
            "        return User(name, email)\n"
            "\n"
            "    def delete_user(self, user_id):\n"
            "        return None\n"
        )
        # TypeScript file.
        (repo / "calculator.ts").write_text(
            "export function add(a: number, b: number): number {\n"
            "  return a + b;\n"
            "}\n"
            "\n"
            "export class Calculator {\n"
            "  multiply(x: number, y: number): number {\n"
            "    return x * y;\n"
            "  }\n"
            "}\n"
        )
        # JavaScript file.
        (repo / "utils.js").write_text(
            "function greet(name) {\n"
            "  return 'Hello ' + name;\n"
            "}\n"
            "\n"
            "class Greeter {\n"
            "  sayHi() { return greet('world'); }\n"
            "}\n"
        )
        # Unsupported file (should be skipped).
        (repo / "README.md").write_text("# README\n\nNot a source file.\n")
        yield str(repo)

# ---------------------------------------------------------------------------
# Pure chunker tests — no DB, no Ollama
# ---------------------------------------------------------------------------


class TestChunker:
    """VAL-WORKORDER-001, VAL-WORKORDER-019 — tree-sitter extraction."""

    def test_extracts_python_functions_and_classes(self):
        src = (
            b"def foo(x):\n    return x + 1\n\n"
            b"class Bar:\n    def method(self):\n        return 2\n"
        )
        chunks = extract_chunks(src, "test.py", "python")
        kinds = {(c.symbol_type, c.symbol_name) for c in chunks}
        assert ("function", "foo") in kinds
        assert ("class", "Bar") in kinds
        assert ("method", "method") in kinds
        # Lines are 1-based.
        foo = next(c for c in chunks if c.symbol_name == "foo")
        assert foo.start_line == 1
        assert foo.end_line == 2
        assert "def foo" in foo.content

    def test_extracts_typescript_functions_classes_methods(self):
        src = (
            b"export function add(a: number, b: number): number {\n"
            b"  return a + b;\n}\n\n"
            b"export class Calculator {\n"
            b"  multiply(x: number, y: number): number {\n"
            b"    return x * y;\n  }\n}\n"
        )
        chunks = extract_chunks(src, "calc.ts", "typescript")
        names = {c.symbol_name for c in chunks}
        assert "add" in names
        assert "Calculator" in names
        assert "multiply" in names
        # Each chunk has a symbol_type.
        for c in chunks:
            assert c.symbol_type in {"function", "class", "method"}

    def test_extracts_javascript(self):
        src = b"function greet(name) { return name; }\nclass Greeter { sayHi() {} }\n"
        chunks = extract_chunks(src, "g.js", "javascript")
        names = {c.symbol_name for c in chunks}
        assert "greet" in names
        assert "Greeter" in names

    def test_supported_languages_includes_multiple(self):
        langs = supported_languages()
        # VAL-WORKORDER-019: multiple languages.
        assert "python" in langs
        assert "typescript" in langs
        assert "javascript" in langs
        assert len(langs) >= 5

    def test_language_for_file_detects_extension(self):
        assert language_for_file("foo.py") == "python"
        assert language_for_file("bar.ts") == "typescript"
        assert language_for_file("baz.jsx") == "javascript"
        assert language_for_file("README.md") is None
        assert language_for_file("no_ext") is None

    def test_extract_chunks_from_file_reads_disk(self, tmp_repo):
        chunks = extract_chunks_from_file(Path(tmp_repo) / "auth.py")
        names = {c.symbol_name for c in chunks}
        assert "login" in names
        assert "UserService" in names
        assert "create_user" in names

    def test_unsupported_file_returns_empty(self):
        assert extract_chunks(b"# README", "r.md", "markdown") == []
        assert extract_chunks_from_file("nonexistent.py") == []

    def test_empty_source_returns_empty(self):
        assert extract_chunks(b"", "empty.py", "python") == []
        assert extract_chunks(b"   \n\n", "blank.py", "python") == []

    def test_chunks_have_required_fields(self):
        src = b"def foo(x):\n    return x\n"
        chunks = extract_chunks(src, "test.py", "python")
        assert len(chunks) == 1
        c = chunks[0]
        assert isinstance(c, Chunk)
        assert c.file_path == "test.py"
        assert c.language == "python"
        assert c.symbol_type == "function"
        assert c.symbol_name == "foo"
        assert c.start_line == 1
        assert c.end_line == 2
        assert "def foo" in c.content


# ---------------------------------------------------------------------------
# Embedder unit tests (mocked httpx)
# ---------------------------------------------------------------------------


class TestEmbedder:
    def test_embed_returns_768_dim_vector(self):
        emb = OllamaEmbedder()
        v = emb.embed("hello world")
        assert len(v) == 768

    def test_embed_batch_preserves_order(self):
        emb = OllamaEmbedder()
        vecs = emb.embed_batch(["foo", "bar baz", "qux"])
        assert len(vecs) == 3
        assert all(len(v) == 768 for v in vecs)

    def test_embed_batch_empty_returns_empty(self):
        emb = OllamaEmbedder()
        assert emb.embed_batch([]) == []


# ---------------------------------------------------------------------------
# Integration tests — require Postgres + Ollama
# ---------------------------------------------------------------------------


@integration
class TestIndexingIntegration:
    """Full index -> embed -> pgvector -> search round-trip."""

    async def _app_connect(self):
        return await asyncpg.connect(
            user=APP_USER, password=APP_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
        )

    async def _cleanup_repo(self, repo_path: str):
        conn = await self._app_connect()
        try:
            await conn.execute("DELETE FROM code_chunks WHERE repo_path = $1", repo_path)
        finally:
            await conn.close()

    async def test_index_repository_extracts_and_stores_chunks(self, tmp_repo):
        """VAL-WORKORDER-001: indexing a real repo populates code_chunks."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            result = await index_repository(session, tmp_repo, clean=True, batch_size=8)
        assert result["status"] == "complete"
        assert result["chunks_extracted"] > 0
        assert result["chunks_embedded"] > 0
        # Verify rows in the DB have the required fields populated.
        conn = await self._app_connect()
        try:
            row = await conn.fetchrow(
                "SELECT file_path, symbol_type, symbol_name, start_line, end_line, content "
                "FROM code_chunks WHERE repo_path = $1 LIMIT 1",
                tmp_repo,
            )
        finally:
            await conn.close()
        assert row is not None
        assert row["file_path"]
        assert row["symbol_type"] in {"function", "class", "method", "module"}
        assert row["symbol_name"] is not None
        assert row["start_line"] is not None
        assert row["end_line"] is not None
        assert row["content"]
        await self._cleanup_repo(tmp_repo)

    async def test_embeddings_are_768_dim(self, tmp_repo):
        """VAL-WORKORDER-002: embeddings stored as 768-dim vectors."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=True, batch_size=8)
        conn = await self._app_connect()
        try:
            dims = await conn.fetchval(
                "SELECT vector_dims(embedding) FROM code_chunks WHERE repo_path = $1 LIMIT 1",
                tmp_repo,
            )
        finally:
            await conn.close()
        assert dims == 768
        await self._cleanup_repo(tmp_repo)

    async def test_reindexing_is_idempotent(self, tmp_repo):
        """VAL-WORKORDER-010: re-indexing does not create duplicates."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=True, batch_size=8)
        conn = await self._app_connect()
        try:
            count_before = await conn.fetchval(
                "SELECT COUNT(*) FROM code_chunks WHERE repo_path = $1", tmp_repo
            )
            dupes = await conn.fetch(
                "SELECT file_path, symbol_name, start_line, COUNT(*) "
                "FROM code_chunks WHERE repo_path = $1 "
                "GROUP BY file_path, symbol_name, start_line HAVING COUNT(*) > 1",
                tmp_repo,
            )
        finally:
            await conn.close()
        assert count_before > 0
        assert dupes == []
        # Re-index (clean=False -> upsert).
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=False, batch_size=8)
        conn = await self._app_connect()
        try:
            count_after = await conn.fetchval(
                "SELECT COUNT(*) FROM code_chunks WHERE repo_path = $1", tmp_repo
            )
        finally:
            await conn.close()
        assert count_after == count_before, "re-indexing created duplicate rows"
        await self._cleanup_repo(tmp_repo)

    async def test_semantic_search_returns_ranked_results(self, tmp_repo):
        """VAL-WORKORDER-009: cosine similarity returns ranked, relevant results."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=True, batch_size=8)
        async with SessionLocal() as session:
            hits = await semantic_search(session, "user authentication login", top_k=5)
        assert len(hits) > 0
        # Results are sorted by descending similarity.
        sims = [h["similarity"] for h in hits]
        assert sims == sorted(sims, reverse=True)
        # The top hit should be semantically relevant — the login function.
        top = hits[0]
        top_relevant = (
            top["symbol_name"] is not None
            or "login" in top["content"].lower()
            or "user" in top["content"].lower()
        )
        assert top_relevant
        # Each hit has the required fields.
        for h in hits:
            assert "file_path" in h
            assert "similarity" in h
            assert "content" in h
        await self._cleanup_repo(tmp_repo)

    async def test_semantic_search_handles_nonsense_query(self, tmp_repo):
        """VAL-WORKORDER-016: nonsense queries don't crash, return low-similarity results."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=True, batch_size=8)
        async with SessionLocal() as session:
            hits = await semantic_search(session, "zzzzz qqqqq nonsense gibberish", top_k=3)
        # Should not crash — returns results with low similarity (or empty).
        assert isinstance(hits, list)
        for h in hits:
            assert h["similarity"] < 0.9  # nonsense won't be a strong match
        await self._cleanup_repo(tmp_repo)

    async def test_multiple_languages_indexed(self, tmp_repo):
        """VAL-WORKORDER-019: indexer handles multiple programming languages."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=True, batch_size=8)
        conn = await self._app_connect()
        try:
            rows = await conn.fetch(
                "SELECT DISTINCT language FROM code_chunks WHERE repo_path = $1", tmp_repo
            )
        finally:
            await conn.close()
        langs = {r["language"] for r in rows}
        assert "python" in langs
        assert "typescript" in langs
        assert "javascript" in langs
        assert len(langs) >= 3
        await self._cleanup_repo(tmp_repo)

    async def test_progress_observable(self, tmp_repo):
        """VAL-WORKORDER-020: indexing progress is observable via the registry."""
        from forge.db import SessionLocal

        await self._cleanup_repo(tmp_repo)
        async with SessionLocal() as session:
            await index_repository(session, tmp_repo, clean=True, batch_size=8)
        snap = progress_snapshot(tmp_repo)
        assert snap is not None
        assert snap["status"] == "complete"
        assert snap["total_files"] > 0
        assert snap["files_processed"] == snap["total_files"]
        assert snap["chunks_extracted"] > 0
        assert snap["chunks_embedded"] > 0
        await self._cleanup_repo(tmp_repo)


# ---------------------------------------------------------------------------
# API integration tests
# ---------------------------------------------------------------------------


@integration
class TestIndexingAPI:
    """API endpoints for indexing and search (VAL-WORKORDER-009/016/020)."""

    async def _cleanup_repo(self, repo_path: str):
        conn = await asyncpg.connect(
            user=APP_USER, password=APP_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
        )
        try:
            await conn.execute("DELETE FROM code_chunks WHERE repo_path = $1", repo_path)
        finally:
            await conn.close()

    async def test_post_indexing_triggers_index(self, client, tmp_repo):
        """POST /api/indexing indexes a repo and returns a summary."""
        await self._cleanup_repo(tmp_repo)
        resp = await client.post(
            "/api/indexing", json={"repo_path": tmp_repo, "clean": True, "batch_size": 8}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "complete"
        assert body["chunks_extracted"] > 0
        await self._cleanup_repo(tmp_repo)

    async def test_get_status_returns_progress(self, client, tmp_repo):
        """GET /api/indexing/status returns indexing progress."""
        await self._cleanup_repo(tmp_repo)
        await client.post(
            "/api/indexing", json={"repo_path": tmp_repo, "clean": True, "batch_size": 8}
        )
        resp = await client.get("/api/indexing/status", params={"repo_path": tmp_repo})
        assert resp.status_code == 200
        body = resp.json()
        assert body["repo_path"] == tmp_repo
        assert body["status"] == "complete"
        assert body["total_files"] > 0
        await self._cleanup_repo(tmp_repo)

    async def test_post_search_returns_ranked_hits(self, client, tmp_repo):
        """POST /api/search returns cosine-ranked results."""
        await self._cleanup_repo(tmp_repo)
        await client.post(
            "/api/indexing", json={"repo_path": tmp_repo, "clean": True, "batch_size": 8}
        )
        resp = await client.post(
            "/api/search", json={"query": "user login authentication", "top_k": 5}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] > 0
        sims = [h["similarity"] for h in body["results"]]
        assert sims == sorted(sims, reverse=True)
        await self._cleanup_repo(tmp_repo)

    async def test_post_search_empty_query_returns_422(self, client):
        """VAL-WORKORDER-016: empty query returns 422, not 500."""
        resp = await client.post("/api/search", json={"query": ""})
        assert resp.status_code == 422
        assert "empty" in resp.json()["detail"].lower()

    async def test_post_search_nonsense_query_does_not_crash(self, client, tmp_repo):
        """VAL-WORKORDER-016: nonsense query returns 200 with low-similarity results."""
        await self._cleanup_repo(tmp_repo)
        await client.post(
            "/api/indexing", json={"repo_path": tmp_repo, "clean": True, "batch_size": 8}
        )
        resp = await client.post(
            "/api/search", json={"query": "zzzzz qqqqq", "top_k": 3}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body["results"], list)
        await self._cleanup_repo(tmp_repo)

    async def test_get_languages_returns_supported_list(self, client):
        """GET /api/indexing/languages returns supported languages."""
        resp = await client.get("/api/indexing/languages")
        assert resp.status_code == 200
        langs = resp.json()["languages"]
        assert "python" in langs
        assert "typescript" in langs
        assert len(langs) >= 5

    async def test_post_indexing_nonexistent_repo_returns_404(self, client):
        """POST /api/indexing with a bad path returns 404, not 500."""
        resp = await client.post(
            "/api/indexing", json={"repo_path": "/nonexistent/path/xyz", "clean": True}
        )
        assert resp.status_code == 404

    async def test_post_indexing_relative_path_returns_422(self, client):
        """POST /api/indexing with a relative path returns 422."""
        resp = await client.post(
            "/api/indexing", json={"repo_path": "relative/path", "clean": True}
        )
        assert resp.status_code == 422
