"""Integration checks against the running Forge Postgres (localhost:5433).

Skipped automatically when the database port is not reachable, so the suite
still runs (static checks only) when containers are down.
"""

from __future__ import annotations

import asyncpg
import pytest

from .conftest import PG_HOST, PG_PORT

SUPERUSER_USER = "forge"
SUPERUSER_PASSWORD = "forge"
APP_USER = "forge_app"
APP_PASSWORD = "forge_app"


def _su_kwargs():
    return dict(user=SUPERUSER_USER, password=SUPERUSER_PASSWORD,
                host=PG_HOST, port=PG_PORT, database="forge")


def _app_kwargs():
    return dict(user=APP_USER, password=APP_PASSWORD,
                host=PG_HOST, port=PG_PORT, database="forge")

KG_TABLES = {
    "requirements",
    "feature_nodes",
    "work_orders",
    "agent_runs",
    "validation_results",
    "audit_events",
    "code_chunks",
    "task_tracking",
}


@pytest.fixture(autouse=True)
def _require_db(pg_available):
    if not pg_available:
        pytest.skip(f"Forge Postgres not reachable at {PG_HOST}:{PG_PORT}")


async def test_pgvector_installed_and_functional():
    conn = await asyncpg.connect(**_su_kwargs())
    try:
        ext = await conn.fetchval("SELECT extversion FROM pg_extension WHERE extname='vector'")
        assert ext is not None, "pgvector extension not installed"
        dist = await conn.fetchval(
            "SELECT '[1,2,3]'::vector(3) <=> '[4,5,6]'::vector(3)"
        )
        assert dist is not None and dist > 0
    finally:
        await conn.close()


async def test_all_kg_tables_exist():
    conn = await asyncpg.connect(**_su_kwargs())
    try:
        rows = await conn.fetch(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        )
        present = {r["tablename"] for r in rows}
        missing = KG_TABLES - present
        assert not missing, f"missing tables: {missing}"
    finally:
        await conn.close()


async def test_code_chunks_embedding_is_vector_768():
    conn = await asyncpg.connect(**_su_kwargs())
    try:
        t = await conn.fetchval(
            "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
            "WHERE attrelid='code_chunks'::regclass AND attname='embedding'"
        )
        assert t == "vector(768)", f"embedding type is {t}"
    finally:
        await conn.close()


async def test_audit_events_is_append_only_for_app_role():
    conn = await asyncpg.connect(**_app_kwargs())
    try:
        eid = await conn.fetchval(
            "INSERT INTO audit_events(entity_type, entity_id, action, actor, metadata) "
            "VALUES('requirement', gen_random_uuid(), 'created', 'test@forge', '{}'::jsonb) "
            "RETURNING id"
        )
        assert eid is not None, "app role should be able to INSERT audit events"

        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("UPDATE audit_events SET action='tampered' WHERE id=$1", eid)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("DELETE FROM audit_events WHERE id=$1", eid)
    finally:
        await conn.close()

    # cleanup as superuser (append-only forbids app-role deletes)
    su = await asyncpg.connect(**_su_kwargs())
    try:
        await su.execute("TRUNCATE audit_events RESTART IDENTITY")
    finally:
        await su.close()


async def test_foreign_key_constraint_enforced():
    conn = await asyncpg.connect(**_su_kwargs())
    try:
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await conn.execute(
                "INSERT INTO feature_nodes(requirement_id, name, description) "
                "VALUES('00000000-0000-0000-0000-000000000000', 'x', 'y')"
            )
    finally:
        await conn.close()
