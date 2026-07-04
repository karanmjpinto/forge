"""Requirements (PRD) CRUD API — integration tests against live Forge Postgres.

Covers VAL-REQ-009 through VAL-REQ-036 (the API-backed assertions) plus
VAL-CROSS-001 (API+UI consistency — API surface only here).

These tests hit the real Forge Postgres on localhost:5433 via the FastAPI
TestClient (which runs the async endpoints in an event loop). They are
skipped automatically when the database is not reachable so the rest of
the suite still passes in environments without Docker.

DB-level assertions (direct psql-style checks) use a per-call ``asyncio.run``
helper so each query runs on its own event loop — this avoids the
"Future attached to a different loop" error that arises when an asyncpg
connection is shared across the TestClient's portal loop and a fixture loop.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import socket
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from .conftest import PG_HOST, PG_PORT

APP_USER = "forge_app"
APP_PASSWORD = "forge_app"
SU_USER = "forge"
SU_PASSWORD = "forge"

NON_EXISTENT_UUID = "00000000-0000-0000-0000-000000000000"


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _port_open(PG_HOST, PG_PORT),
    reason=f"Forge Postgres not reachable at {PG_HOST}:{PG_PORT}",
)


# ---------------------------------------------------------------------------
# DB helpers — each call runs on a fresh event loop via asyncio.run()
# ---------------------------------------------------------------------------


def _app_connect_kwargs() -> dict:
    return dict(
        user=APP_USER, password=APP_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
    )


def _su_connect_kwargs() -> dict:
    return dict(
        user=SU_USER, password=SU_PASSWORD, host=PG_HOST, port=PG_PORT, database="forge"
    )


async def _app_query(sql: str, *args):
    """Run a single query as forge_app and return the rows."""
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _app_fetchrow(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchrow(sql, *args)
    finally:
        await conn.close()


async def _app_fetchval(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


async def _app_execute(sql: str, *args) -> str:
    """Execute as forge_app; return the status string. Raises on privilege errors."""
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


def app_fetchrow(sql: str, *args):
    return asyncio.run(_app_fetchrow(sql, *args))


def app_fetchval(sql: str, *args):
    return asyncio.run(_app_fetchval(sql, *args))


def app_fetch(sql: str, *args):
    return asyncio.run(_app_query(sql, *args))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def client():
    from forge.api import app

    return TestClient(app)


def _create(client: TestClient, **overrides) -> dict:
    """Helper: create a requirement, return the JSON body."""
    payload = {"title": "T", "content": "C", "author": "author@x.c"}
    payload.update(overrides)
    resp = client.post("/api/requirements", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _parse_meta(raw):
    """asyncpg may return JSONB as a str or already-parsed dict."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return json.loads(raw)
    return raw


# ---------------------------------------------------------------------------
# VAL-REQ-009: POST creates a new Requirement
# ---------------------------------------------------------------------------


def test_post_creates_requirement(client):
    resp = client.post(
        "/api/requirements",
        json={
            "title": "My PRD",
            "content": "# Heading\n\nbody",
            "author": "pm@forge",
            "structured_fields": {
                "goals": ["g1", "g2"],
                "non_goals": ["ng1"],
                "success_metrics": ["sm1"],
                "constraints": ["c1"],
            },
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert "id" in body
    UUID(body["id"])  # validates it is a parseable UUID
    assert body["title"] == "My PRD"
    assert body["content"] == "# Heading\n\nbody"
    assert body["structured_fields"]["goals"] == ["g1", "g2"]
    assert body["version"] == 1
    assert body["status"] == "draft"
    assert body["author"] == "pm@forge"
    assert body["created_at"] is not None
    assert body["updated_at"] is not None


# ---------------------------------------------------------------------------
# VAL-REQ-010: POST validates required fields
# ---------------------------------------------------------------------------


def test_post_missing_title_returns_422(client):
    resp = client.post(
        "/api/requirements", json={"content": "c", "author": "a@b.c"}
    )
    assert resp.status_code == 422


def test_post_missing_author_returns_422(client):
    resp = client.post(
        "/api/requirements", json={"title": "t", "content": "c"}
    )
    assert resp.status_code == 422


def test_post_empty_content_returns_422(client):
    resp = client.post(
        "/api/requirements", json={"title": "t", "content": "", "author": "a@b.c"}
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# VAL-REQ-011: GET /api/requirements/:id retrieves a single Requirement
# ---------------------------------------------------------------------------


def test_get_requirement_by_id(client):
    created = _create(client, title="Get Me", content="body text")
    resp = client.get(f"/api/requirements/{created['id']}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == created["id"]
    assert body["title"] == "Get Me"
    assert body["content"] == "body text"
    assert body["version"] == 1
    assert body["status"] == "draft"


# ---------------------------------------------------------------------------
# VAL-REQ-012: GET non-existent UUID returns 404
# ---------------------------------------------------------------------------


def test_get_nonexistent_returns_404(client):
    resp = client.get(f"/api/requirements/{NON_EXISTENT_UUID}")
    assert resp.status_code == 404
    body = resp.json()
    assert "detail" in body


# ---------------------------------------------------------------------------
# VAL-REQ-013: GET list returns non-archived requirements
# ---------------------------------------------------------------------------


def test_list_excludes_archived(client):
    a = _create(client, title="List A")
    b = _create(client, title="List B")
    # archive A
    client.delete(f"/api/requirements/{a['id']}")
    resp = client.get("/api/requirements")
    assert resp.status_code == 200
    items = resp.json()
    ids = {item["id"] for item in items}
    assert b["id"] in ids
    assert a["id"] not in ids
    for item in items:
        assert item["status"] != "archived"


# ---------------------------------------------------------------------------
# VAL-REQ-014: GET list supports pagination
# ---------------------------------------------------------------------------


def test_pagination(client):
    created = [_create(client, title=f"Page {i}") for i in range(5)]
    created_ids = {c["id"] for c in created}

    page1 = client.get("/api/requirements?limit=2&offset=0")
    assert page1.status_code == 200
    assert page1.headers.get("X-Total-Count") is not None
    assert int(page1.headers["X-Total-Count"]) >= 5
    assert len(page1.json()) <= 2

    page2 = client.get("/api/requirements?limit=2&offset=2")
    assert page2.status_code == 200
    p1_ids = {item["id"] for item in page1.json()}
    p2_ids = {item["id"] for item in page2.json()}
    # Page 2 returns a different subset than page 1
    assert p1_ids.isdisjoint(p2_ids)
    # Both pages draw from the created set
    assert p1_ids.issubset(created_ids) or p2_ids.issubset(created_ids)


# ---------------------------------------------------------------------------
# VAL-REQ-015: PUT updates with version increment and updated_at change
# ---------------------------------------------------------------------------


def test_put_increments_version_and_updated_at(client):
    created = _create(client, title="V1", content="c1")
    resp = client.put(
        f"/api/requirements/{created['id']}",
        json={"title": "V2", "content": "c2"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == created["version"] + 1
    assert body["title"] == "V2"
    assert body["content"] == "c2"
    assert body["updated_at"] != created["updated_at"]


# ---------------------------------------------------------------------------
# VAL-REQ-016: PUT with invalid UUID -> 404, malformed UUID -> 422
# ---------------------------------------------------------------------------


def test_put_nonexistent_returns_404(client):
    resp = client.put(
        f"/api/requirements/{NON_EXISTENT_UUID}", json={"title": "x"}
    )
    assert resp.status_code == 404


def test_put_malformed_uuid_returns_422(client):
    resp = client.put("/api/requirements/not-a-uuid", json={"title": "x"})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# VAL-REQ-017: partial update does not null out unspecified fields
# ---------------------------------------------------------------------------


def test_partial_update_preserves_other_fields(client):
    created = _create(
        client,
        title="Orig",
        content="orig content",
        structured_fields={"goals": ["g1"], "constraints": ["c1"]},
    )
    resp = client.put(
        f"/api/requirements/{created['id']}", json={"title": "New Title"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "New Title"
    # content, structured_fields, author preserved
    assert body["content"] == "orig content"
    assert body["structured_fields"] == {"goals": ["g1"], "constraints": ["c1"]}
    assert body["author"] == "author@x.c"


# ---------------------------------------------------------------------------
# VAL-REQ-018: created PRD persists with stable UUID
# ---------------------------------------------------------------------------


def test_persists_with_stable_uuid(client):
    created = _create(client, title="Persist Test", content="pc")
    rid = UUID(created["id"])

    row = app_fetchrow(
        "SELECT id, title, content, version, status, author FROM requirements WHERE id=$1",
        rid,
    )
    assert row is not None
    assert row["title"] == "Persist Test"
    assert row["version"] == 1
    assert row["status"] == "draft"
    assert row["author"] == "author@x.c"
    # stable — querying the same ID returns the same row
    row2 = app_fetchrow("SELECT id FROM requirements WHERE id=$1", rid)
    assert row2["id"] == rid


# ---------------------------------------------------------------------------
# VAL-REQ-019: structured_fields stored as valid JSONB
# ---------------------------------------------------------------------------


def test_structured_fields_stored_as_jsonb(client):
    sf = {
        "goals": ["g1", "g2"],
        "non_goals": ["ng1"],
        "success_metrics": ["sm"],
        "constraints": ["c"],
    }
    created = _create(client, title="SF Test", content="c", structured_fields=sf)
    raw = app_fetchval(
        "SELECT structured_fields::text FROM requirements WHERE id=$1",
        UUID(created["id"]),
    )
    parsed = json.loads(raw)
    assert parsed["goals"] == ["g1", "g2"]
    assert parsed["non_goals"] == ["ng1"]
    assert parsed["success_metrics"] == ["sm"]
    assert parsed["constraints"] == ["c"]


# ---------------------------------------------------------------------------
# VAL-REQ-020: updating via API updates the Postgres row
# ---------------------------------------------------------------------------


def test_update_persists_to_postgres(client):
    created = _create(client, title="Before", content="before")
    client.put(
        f"/api/requirements/{created['id']}",
        json={"title": "After", "content": "after"},
    )
    row = app_fetchrow(
        "SELECT title, content, version FROM requirements WHERE id=$1",
        UUID(created["id"]),
    )
    assert row["title"] == "After"
    assert row["content"] == "after"
    assert row["version"] == 2


# ---------------------------------------------------------------------------
# VAL-REQ-021: status transitions validated (draft, approved, archived)
# ---------------------------------------------------------------------------


def test_invalid_status_rejected(client):
    created = _create(client, title="Status Test")
    resp = client.put(
        f"/api/requirements/{created['id']}", json={"status": "published"}
    )
    assert resp.status_code == 422


def test_valid_status_transitions(client):
    created = _create(client, title="Status OK")
    # draft -> approved
    r = client.put(f"/api/requirements/{created['id']}", json={"status": "approved"})
    assert r.status_code == 200
    assert r.json()["status"] == "approved"
    # approved -> archived
    r = client.put(f"/api/requirements/{created['id']}", json={"status": "archived"})
    assert r.status_code == 200
    assert r.json()["status"] == "archived"
    # archived -> draft (restore)
    r = client.put(f"/api/requirements/{created['id']}", json={"status": "draft"})
    assert r.status_code == 200
    assert r.json()["status"] == "draft"


# ---------------------------------------------------------------------------
# VAL-REQ-022: DELETE soft-deletes (archives)
# ---------------------------------------------------------------------------


def test_delete_soft_deletes(client):
    created = _create(client, title="Archive Me")
    resp = client.delete(f"/api/requirements/{created['id']}")
    assert resp.status_code == 200
    # row still exists with status='archived'
    db_status = app_fetchval(
        "SELECT status FROM requirements WHERE id=$1", UUID(created["id"])
    )
    assert db_status == "archived"
    # list excludes it
    listing = client.get("/api/requirements").json()
    assert created["id"] not in {i["id"] for i in listing}
    # get by id still returns it
    detail = client.get(f"/api/requirements/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "archived"


# ---------------------------------------------------------------------------
# VAL-REQ-023: deleting already-archived is idempotent
# ---------------------------------------------------------------------------


def test_delete_idempotent(client):
    created = _create(client, title="Idempotent")
    r1 = client.delete(f"/api/requirements/{created['id']}")
    assert r1.status_code == 200
    r2 = client.delete(f"/api/requirements/{created['id']}")
    assert r2.status_code == 200
    assert r2.json()["status"] == "archived"


# ---------------------------------------------------------------------------
# VAL-REQ-024: archived requirements can be restored
# ---------------------------------------------------------------------------


def test_restore_archived(client):
    created = _create(client, title="Restorable")
    client.delete(f"/api/requirements/{created['id']}")
    # not in list
    before = client.get("/api/requirements").json()
    assert created["id"] not in {i["id"] for i in before}
    # restore
    r = client.put(f"/api/requirements/{created['id']}", json={"status": "draft"})
    assert r.status_code == 200
    assert r.json()["status"] == "draft"
    # now in list
    after = client.get("/api/requirements").json()
    assert created["id"] in {i["id"] for i in after}


# ---------------------------------------------------------------------------
# VAL-REQ-025/026/027: audit events for create/update/archive
# ---------------------------------------------------------------------------


def test_audit_event_on_create(client):
    created = _create(client, title="Audit Create", author="creator@x.c")
    row = app_fetchrow(
        "SELECT action, actor, metadata FROM audit_events "
        "WHERE entity_type='requirement' AND entity_id=$1 AND action='created' "
        "ORDER BY created_at DESC LIMIT 1",
        UUID(created["id"]),
    )
    assert row is not None
    assert row["actor"] == "creator@x.c"
    meta = _parse_meta(row["metadata"])
    assert meta["title"] == "Audit Create"


def test_audit_event_on_update(client):
    created = _create(client, title="Audit Update Orig")
    client.put(
        f"/api/requirements/{created['id']}",
        json={"title": "Audit Update New", "actor": "updater@x.c"},
    )
    row = app_fetchrow(
        "SELECT action, actor, metadata FROM audit_events "
        "WHERE entity_type='requirement' AND entity_id=$1 AND action='updated' "
        "ORDER BY created_at DESC LIMIT 1",
        UUID(created["id"]),
    )
    assert row is not None
    assert row["actor"] == "updater@x.c"
    meta = _parse_meta(row["metadata"])
    assert "changes" in meta
    assert meta["changes"]["title"]["old"] == "Audit Update Orig"
    assert meta["changes"]["title"]["new"] == "Audit Update New"


def test_audit_event_on_archive(client):
    created = _create(client, title="Audit Archive")
    client.delete(f"/api/requirements/{created['id']}?actor=archiver@x.c")
    row = app_fetchrow(
        "SELECT action, actor FROM audit_events "
        "WHERE entity_type='requirement' AND entity_id=$1 AND action='archived' "
        "ORDER BY created_at DESC LIMIT 1",
        UUID(created["id"]),
    )
    assert row is not None
    assert row["actor"] == "archiver@x.c"


# ---------------------------------------------------------------------------
# VAL-REQ-028: audit events are immutable
# ---------------------------------------------------------------------------


def test_audit_events_immutable():
    # forge_app cannot UPDATE or DELETE audit_events (revoked at DB level)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        asyncio.run(_app_execute("UPDATE audit_events SET action='tampered' WHERE id=1"))
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        asyncio.run(_app_execute("DELETE FROM audit_events WHERE id=1"))


# ---------------------------------------------------------------------------
# VAL-REQ-029: audit metadata captures relevant context
# ---------------------------------------------------------------------------


def test_audit_metadata_captures_context(client):
    created = _create(client, title="Meta Context")
    # update to capture diff
    client.put(
        f"/api/requirements/{created['id']}",
        json={"content": "new content"},
    )
    # archive to capture prior_status
    client.delete(f"/api/requirements/{created['id']}")
    rows = app_fetch(
        "SELECT action, metadata FROM audit_events "
        "WHERE entity_type='requirement' AND entity_id=$1 "
        "ORDER BY created_at ASC",
        UUID(created["id"]),
    )
    actions = {r["action"] for r in rows}
    assert {"created", "updated", "archived"}.issubset(actions)
    for r in rows:
        m = _parse_meta(r["metadata"])
        assert m is not None
        if r["action"] == "created":
            assert "title" in m
        if r["action"] == "updated":
            assert "changes" in m
        if r["action"] == "archived":
            assert "prior_status" in m


# ---------------------------------------------------------------------------
# VAL-REQ-032: concurrent creation does not cause collisions
# ---------------------------------------------------------------------------


def test_concurrent_creation_safe(client):
    def create_one(i):
        return _create(client, title=f"Concurrent {i}", author=f"u{i}@x.c")["id"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        ids = list(ex.map(create_one, range(16)))
    assert len(ids) == 16
    assert len(set(ids)) == 16  # all distinct UUIDs


# ---------------------------------------------------------------------------
# VAL-REQ-033: large markdown content handled correctly
# ---------------------------------------------------------------------------


def test_large_content_handled(client):
    big = "# Big PRD\n\n" + ("lorem ipsum " * 3000)  # ~36KB
    resp = client.post(
        "/api/requirements",
        json={"title": "Big", "content": big, "author": "big@x.c"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["content"] == big
    # retrieve and confirm not truncated
    got = client.get(f"/api/requirements/{body['id']}")
    assert got.json()["content"] == big


# ---------------------------------------------------------------------------
# VAL-REQ-034: special characters and unicode preserved
# ---------------------------------------------------------------------------


def test_unicode_and_special_chars_preserved(client):
    title = 'café 日本語 "quotes" <angle> # * _ `backtick`'
    content = "emoji 🚀 — emdash — newline\n\ttab"
    resp = client.post(
        "/api/requirements",
        json={"title": title, "content": content, "author": "uni@x.c"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["title"] == title
    assert body["content"] == content
    got = client.get(f"/api/requirements/{body['id']}")
    assert got.json()["title"] == title
    assert got.json()["content"] == content


# ---------------------------------------------------------------------------
# VAL-REQ-035: CORS headers allow frontend origin
# ---------------------------------------------------------------------------


def test_cors_preflight(client):
    resp = client.options(
        "/api/requirements",
        headers={
            "Origin": "http://localhost:3101",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3101"
    assert "GET" in resp.headers.get("access-control-allow-methods", "")


def test_cors_actual_request(client):
    resp = client.get(
        "/api/requirements", headers={"Origin": "http://localhost:3101"}
    )
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3101"


# ---------------------------------------------------------------------------
# VAL-REQ-036: OpenAPI docs accessible
# ---------------------------------------------------------------------------


def test_openapi_docs_accessible(client):
    resp = client.get("/docs")
    assert resp.status_code == 200
    assert "html" in resp.text.lower()


def test_openapi_schema_has_requirement_paths(client):
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    paths = schema["paths"]
    assert "/api/requirements" in paths
    assert "/api/requirements/{requirement_id}" in paths
    methods = set(paths["/api/requirements"].keys())
    assert {"get", "post"}.issubset(methods)
    detail_methods = set(paths["/api/requirements/{requirement_id}"].keys())
    assert {"get", "put", "delete"}.issubset(detail_methods)
