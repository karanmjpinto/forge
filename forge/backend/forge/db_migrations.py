"""Idempotent schema migrations for Forge Postgres.

The canonical schema lives in ``docker/postgres/init.sql`` (run once on
first container start). This module applies incremental schema changes
(additions, indexes, new tables) to an already-running database so that
workers adding new columns don't require a destructive database recreate.

Each migration is wrapped in ``IF NOT EXISTS`` / ``DO $$ ... $$`` guards
so running this module multiple times is safe (idempotent). The module
is invoked from the FastAPI startup event (see ``forge/api/__init__.py``).

M6 governance additions (VAL-GOV-001 through VAL-GOV-020):
- ``agent_runs.commit_hash``, ``merged_at``, ``merged_by`` columns
- ``agent_runs_commit_hash_idx`` index for reverse trace queries
- ``audit_events_metadata_gin_idx`` GIN index for JSONB commit_hash lookup
- ``approval_gates`` table for configurable human sign-off (VAL-GOV-007)
"""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from forge.config import settings

logger = logging.getLogger(__name__)


# Each statement is idempotent (uses IF NOT EXISTS / DO blocks).
_MIGRATIONS: list[str] = [
    # --- M6: agent_runs columns for merge / commit hash (VAL-GOV-003) ---
    "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS commit_hash TEXT",
    "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS merged_at TIMESTAMPTZ",
    "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS merged_by TEXT",
    # --- M6: index for reverse trace by commit hash (VAL-GOV-003, VAL-CROSS-023) ---
    """
    CREATE INDEX IF NOT EXISTS agent_runs_commit_hash_idx
        ON agent_runs (commit_hash) WHERE commit_hash IS NOT NULL
    """,
    # --- M6: GIN index on audit_events.metadata for commit_hash lookup (VAL-GOV-006) ---
    """
    CREATE INDEX IF NOT EXISTS audit_events_metadata_gin_idx
        ON audit_events USING gin (metadata jsonb_path_ops)
    """,
    # --- M6: approval_gates table (VAL-GOV-007) ---
    """
    CREATE TABLE IF NOT EXISTS approval_gates (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        branch TEXT NOT NULL UNIQUE,
        enabled BOOLEAN NOT NULL DEFAULT TRUE,
        require_sign_off BOOLEAN NOT NULL DEFAULT TRUE,
        updated_by TEXT NOT NULL DEFAULT 'system',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    # Seed default "main" gate if not present.
    """
    INSERT INTO approval_gates (branch, enabled, require_sign_off, updated_by)
    VALUES ('main', true, true, 'system')
    ON CONFLICT (branch) DO NOTHING
    """,
    # Grant CRUD on approval_gates to forge_app (idempotent).
    "GRANT SELECT, INSERT, UPDATE, DELETE ON approval_gates TO forge_app",
    # --- M7: Yjs document state persistence (VAL-COLLAB-012) ---
    # The full Yjs update binary is stored per document name so the
    # y-websocket server can restore document state after a restart.
    """
    CREATE TABLE IF NOT EXISTS yjs_documents (
        doc_name VARCHAR(255) PRIMARY KEY,
        state BYTEA NOT NULL,
        state_vector BYTEA NOT NULL DEFAULT ''::bytea,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "GRANT SELECT, INSERT, UPDATE, DELETE ON yjs_documents TO forge_app",
    # --- M7: Threaded comments on any node (VAL-COLLAB-005/006/011) ---
    # entity_type ∈ {requirement, feature_node, work_order}. Threading via
    # self-referential parent_comment_id (NULL for top-level comments).
    """
    CREATE TABLE IF NOT EXISTS comments (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        entity_type VARCHAR(32) NOT NULL,
        entity_id UUID NOT NULL,
        parent_comment_id UUID REFERENCES comments(id) ON DELETE CASCADE,
        author VARCHAR(255) NOT NULL,
        body TEXT NOT NULL,
        metadata JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS comments_entity_idx
        ON comments (entity_type, entity_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS comments_parent_idx
        ON comments (parent_comment_id) WHERE parent_comment_id IS NOT NULL
    """,
    "GRANT SELECT, INSERT, UPDATE, DELETE ON comments TO forge_app",
    # --- M8: benchmark_runs table (VAL-BENCH-001 through VAL-BENCH-015) ---
    # Stores one row per benchmark task execution so run results are
    # queryable via GET /api/benchmark/results/{run_id}. The canonical
    # report artifact is also written to benchmark/results/report.md
    # (VAL-BENCH-011).
    """
    CREATE TABLE IF NOT EXISTS benchmark_runs (
        run_id UUID PRIMARY KEY,
        task_id TEXT NOT NULL,
        task_name TEXT NOT NULL,
        category TEXT NOT NULL,
        status TEXT NOT NULL,
        skip_llm BOOLEAN NOT NULL DEFAULT TRUE,
        started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        completed_at TIMESTAMPTZ,
        metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
        entity_ids JSONB NOT NULL DEFAULT '{}'::jsonb,
        validation_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
        agent_run_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
        traceability JSONB NOT NULL DEFAULT '{}'::jsonb,
        error TEXT,
        reproducibility_salt TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS benchmark_runs_task_id_idx
        ON benchmark_runs (task_id)
    """,
    """
    CREATE INDEX IF NOT EXISTS benchmark_runs_started_at_idx
        ON benchmark_runs (started_at DESC)
    """,
    "GRANT SELECT, INSERT, UPDATE, DELETE ON benchmark_runs TO forge_app",
]


async def run_migrations(engine: AsyncEngine | None = None) -> None:
    """Apply all pending idempotent migrations.

    Called from the FastAPI startup event. Each statement is wrapped in
    IF NOT EXISTS / ON CONFLICT so re-running is safe. Failures are logged
    but do not crash the app — the API can still serve requests against
    the existing schema.

    DDL statements (CREATE TABLE, ALTER TABLE, CREATE INDEX) require
    elevated privileges that the ``forge_app`` role does not have, so the
    migration runner connects as the admin role (``db_admin_user``) when
    ``engine`` is not provided. When an explicit engine is passed (e.g.
    in tests), that engine is used as-is.
    """
    own_engine = engine is None
    if engine is None:
        engine = create_async_engine(
            settings.database_admin_url, pool_pre_ping=True
        )
    try:
        async with engine.begin() as conn:
            for stmt in _MIGRATIONS:
                try:
                    await conn.execute(text(stmt))
                except Exception as exc:  # noqa: BLE001
                    logger.debug(
                        "Migration statement skipped: %s — %s",
                        stmt.strip()[:80],
                        exc,
                    )
        logger.info("Forge schema migrations applied")
    finally:
        if own_engine:
            await engine.dispose()
