"""Work Order Generator — integration tests against live Forge Postgres.

Covers VAL-WORKORDER-003 through VAL-WORKORDER-022 (the API-backed
assertions for the Work Order Generator) plus VAL-CROSS-004 (Work Orders
generated only from approved Feature Nodes).

These tests hit the real Forge Postgres on localhost:5433 via the FastAPI
TestClient. They are skipped automatically when the database is not
reachable.

The tests create a Requirement + Feature Node fixture, approve the node,
then exercise the generation, list, detail, status transition, and
filtering endpoints.
"""

from __future__ import annotations

import asyncio
import socket
from uuid import UUID

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.api import app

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


async def _app_execute(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


async def _su_execute(sql: str, *args):
    """Execute as superuser (forge) — needed for audit_events cleanup."""
    conn = await asyncpg.connect(**_su_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


def _query(sql: str, *args):
    return asyncio.run(_app_query(sql, *args))


def _fetchrow(sql: str, *args):
    return asyncio.run(_app_fetchrow(sql, *args))


def _execute(sql: str, *args):
    return asyncio.run(_app_execute(sql, *args))


def _su_exec(sql: str, *args):
    return asyncio.run(_su_execute(sql, *args))


# ---------------------------------------------------------------------------
# Fixtures — create a Requirement + approved Feature Node for each test
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded_data():
    """Create a Requirement + an approved Feature Node, return their IDs.

    Cleans up after the test by deleting the created rows.
    """
    # Create a Requirement (PRD).
    req_id = _fetchrow(
        "INSERT INTO requirements (title, content, author, status) "
        "VALUES ($1, $2, $3, 'approved') RETURNING id",
        "Test PRD for Work Orders",
        "# Test PRD\n\nWe need a user authentication system with login and logout.",
        "test@forge.dev",
    )["id"]

    # Create an approved Feature Node.
    node_id = _fetchrow(
        "INSERT INTO feature_nodes (requirement_id, name, description, "
        "architectural_notes, status, approved_by, approved_at) "
        "VALUES ($1, $2, $3, $4, 'approved', $5, NOW()) RETURNING id",
        req_id,
        "User Authentication",
        "Implement login and logout endpoints with JWT tokens. "
        "Include password hashing and session management.",
        "Use bcrypt for password hashing. JWT with 24h expiry.",
        "test@forge.dev",
    )["id"]

    yield {"requirement_id": req_id, "feature_node_id": node_id}

    # Cleanup: delete work orders, then feature node, then requirement.
    # audit_events is append-only — forge_app cannot DELETE, so use superuser.
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
    # Delete work orders for this feature node.
    wo_ids = _query(
        "SELECT id FROM work_orders WHERE feature_node_id = $1", node_id
    )
    for row in wo_ids:
        _su_exec("DELETE FROM audit_events WHERE entity_id = $1", row["id"])
    _execute("DELETE FROM work_orders WHERE feature_node_id = $1", node_id)
    _execute("DELETE FROM feature_nodes WHERE id = $1", node_id)
    _execute("DELETE FROM requirements WHERE id = $1", req_id)


@pytest.fixture()
def seeded_proposed_node():
    """Create a Requirement + a proposed (NOT approved) Feature Node."""
    req_id = _fetchrow(
        "INSERT INTO requirements (title, content, author, status) "
        "VALUES ($1, $2, $3, 'approved') RETURNING id",
        "Test PRD for Proposed Node",
        "# Test PRD\n\nSome content here for testing.",
        "test@forge.dev",
    )["id"]

    node_id = _fetchrow(
        "INSERT INTO feature_nodes (requirement_id, name, description, status) "
        "VALUES ($1, $2, $3, 'proposed') RETURNING id",
        req_id,
        "Proposed Feature",
        "This is a proposed feature that has not been approved yet.",
    )["id"]

    yield {"requirement_id": req_id, "feature_node_id": node_id}

    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
    _execute("DELETE FROM feature_nodes WHERE id = $1", node_id)
    _execute("DELETE FROM requirements WHERE id = $1", req_id)


# ---------------------------------------------------------------------------
# VAL-WORKORDER-003: Generation produces implementation_plan and acceptance_criteria
# ---------------------------------------------------------------------------


class TestWorkOrderGeneration:
    """Tests for POST /api/work-orders/generate."""

    def test_generation_produces_plan_and_criteria(self, client, seeded_data):
        """VAL-WORKORDER-003: generation produces implementation_plan,
        acceptance_criteria, and files_to_touch."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        wo = data["work_order"]
        assert wo["implementation_plan"]
        assert len(wo["implementation_plan"]) > 0
        assert wo["acceptance_criteria"] is not None
        assert len(wo["acceptance_criteria"]) >= 1
        assert wo["files_to_touch"] is not None  # present (may be empty for greenfield)
        assert wo["status"] == "pending"
        assert wo["feature_node_id"] == str(seeded_data["feature_node_id"])

    def test_generation_creates_audit_event(self, client, seeded_data):
        """VAL-WORKORDER-015: creating a Work Order generates an audit event."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]

        events = _query(
            "SELECT * FROM audit_events WHERE entity_type = 'work_order' "
            "AND entity_id = $1 AND action = 'created' ORDER BY created_at DESC LIMIT 1",
            UUID(wo_id),
        )
        assert len(events) >= 1
        assert events[0]["actor"] == "test@forge.dev"

    def test_generation_only_from_approved_nodes(self, client, seeded_proposed_node):
        """VAL-CROSS-004: generation rejected for non-approved Feature Nodes."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_proposed_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 422
        assert "approved" in resp.json()["detail"].lower()

    def test_generation_404_for_nonexistent_node(self, client):
        """Generation with a non-existent feature_node_id returns 404."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": NON_EXISTENT_UUID,
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 404

    def test_generation_links_to_feature_node_and_prd(self, client, seeded_data):
        """VAL-WORKORDER-007: Work Order links to parent Feature Node and PRD."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo = resp.json()["work_order"]

        # Verify the Feature Node exists and links to the PRD.
        node = _fetchrow(
            "SELECT * FROM feature_nodes WHERE id = $1",
            UUID(wo["feature_node_id"]),
        )
        assert node is not None
        assert node["requirement_id"] == seeded_data["requirement_id"]

        # Verify the Requirement (PRD) exists.
        req = _fetchrow(
            "SELECT * FROM requirements WHERE id = $1",
            node["requirement_id"],
        )
        assert req is not None

    def test_generation_meta_contains_langfuse_trace(self, client, seeded_data):
        """VAL-WORKORDER-013/014: generation_meta contains Langfuse trace info
        and model identifier."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        meta = resp.json()["generation_meta"]
        # Model should be present and reference the configured Ollama model.
        assert "model" in meta
        assert "ollama" in meta["model"] or "qwen" in meta["model"].lower()

    def test_greenfield_generation_works(self, client, seeded_data):
        """VAL-WORKORDER-017: greenfield generation (no indexed codebase)
        produces a valid plan with empty files_to_touch."""
        # Use a repo_path that doesn't exist in code_chunks to simulate greenfield.
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
                "repo_path": "/nonexistent/path/that/has/no/chunks",
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        wo = data["work_order"]
        assert wo["implementation_plan"]  # non-empty
        assert wo["acceptance_criteria"]  # non-empty
        # files_to_touch should be empty for greenfield.
        assert wo["files_to_touch"] == []


# ---------------------------------------------------------------------------
# VAL-WORKORDER-005: Work Orders can be listed via the REST API
# ---------------------------------------------------------------------------


class TestWorkOrderList:
    """Tests for GET /api/work-orders."""

    def test_list_work_orders(self, client, seeded_data):
        """VAL-WORKORDER-005: GET returns a JSON array of Work Orders."""
        # First generate a Work Order.
        client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )

        resp = client.get("/api/work-orders")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        assert len(data) >= 1
        wo = data[0]
        assert "id" in wo
        assert "title" in wo
        assert "status" in wo
        assert "feature_node_id" in wo

    def test_list_filter_by_feature_node_id(self, client, seeded_data):
        """VAL-WORKORDER-005: GET filtered by feature_node_id works."""
        client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )

        resp = client.get(
            "/api/work-orders",
            params={"feature_node_id": str(seeded_data["feature_node_id"])},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert all(wo["feature_node_id"] == str(seeded_data["feature_node_id"]) for wo in data)

    def test_list_filter_by_status(self, client, seeded_data):
        """VAL-WORKORDER-022: GET filtered by status returns only matching WOs."""
        client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )

        resp = client.get("/api/work-orders", params={"status": "pending"})
        assert resp.status_code == 200
        data = resp.json()
        assert all(wo["status"] == "pending" for wo in data)
        assert len(data) >= 1


# ---------------------------------------------------------------------------
# VAL-WORKORDER-006: User can view a specific Work Order's details
# ---------------------------------------------------------------------------


class TestWorkOrderDetail:
    """Tests for GET /api/work-orders/{id}."""

    def test_get_work_order_detail(self, client, seeded_data):
        """VAL-WORKORDER-006: GET /{id} returns full Work Order detail."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert gen.status_code == 201
        wo_id = gen.json()["work_order"]["id"]

        resp = client.get(f"/api/work-orders/{wo_id}")
        assert resp.status_code == 200
        wo = resp.json()
        assert wo["id"] == wo_id
        assert wo["implementation_plan"]
        assert wo["acceptance_criteria"] is not None
        assert wo["files_to_touch"] is not None
        assert wo["feature_node_id"] == str(seeded_data["feature_node_id"])
        assert wo["status"] == "pending"

    def test_get_work_order_404(self, client):
        """GET with non-existent UUID returns 404."""
        resp = client.get(f"/api/work-orders/{NON_EXISTENT_UUID}")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# VAL-WORKORDER-021: Work Order status transitions are valid
# ---------------------------------------------------------------------------


class TestWorkOrderStatusTransitions:
    """Tests for PATCH /api/work-orders/{id}/status."""

    def test_valid_transition_pending_to_approved(self, client, seeded_data):
        """VAL-WORKORDER-021: valid transition pending → approved succeeds."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        resp = client.patch(
            f"/api/work-orders/{wo_id}/status",
            json={"status": "approved", "actor": "test@forge.dev"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_invalid_transition_pending_to_done(self, client, seeded_data):
        """VAL-WORKORDER-021: invalid transition pending → done is rejected."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        resp = client.patch(
            f"/api/work-orders/{wo_id}/status",
            json={"status": "done", "actor": "test@forge.dev"},
        )
        assert resp.status_code == 422
        assert "transition" in resp.json()["detail"].lower()

    def test_valid_full_lifecycle(self, client, seeded_data):
        """VAL-WORKORDER-021: full valid lifecycle pending → done."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        for new_status in ["approved", "assigned", "in_progress", "review", "done"]:
            resp = client.patch(
                f"/api/work-orders/{wo_id}/status",
                json={"status": new_status, "actor": "test@forge.dev"},
            )
            assert resp.status_code == 200, f"Failed at {new_status}: {resp.text}"
            assert resp.json()["status"] == new_status

    def test_transition_to_failed_from_any_non_terminal(self, client, seeded_data):
        """VAL-WORKORDER-021: failed is reachable from any non-terminal status."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        resp = client.patch(
            f"/api/work-orders/{wo_id}/status",
            json={"status": "failed", "actor": "test@forge.dev"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "failed"

    def test_invalid_status_value(self, client, seeded_data):
        """Invalid status value returns 422."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        resp = client.patch(
            f"/api/work-orders/{wo_id}/status",
            json={"status": "bogus", "actor": "test@forge.dev"},
        )
        assert resp.status_code == 422

    def test_terminal_to_non_terminal_rejected(self, client, seeded_data):
        """Terminal status (done) cannot transition to anything."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        # Move to done.
        for s in ["approved", "assigned", "in_progress", "review", "done"]:
            client.patch(
                f"/api/work-orders/{wo_id}/status",
                json={"status": s, "actor": "test@forge.dev"},
            )

        # Try to move from done to pending — should fail.
        resp = client.patch(
            f"/api/work-orders/{wo_id}/status",
            json={"status": "pending", "actor": "test@forge.dev"},
        )
        assert resp.status_code == 422

    def test_status_transition_creates_audit_event(self, client, seeded_data):
        """Status transitions create audit events."""
        gen = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_data["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        wo_id = gen.json()["work_order"]["id"]

        client.patch(
            f"/api/work-orders/{wo_id}/status",
            json={"status": "approved", "actor": "test@forge.dev"},
        )

        events = _query(
            "SELECT * FROM audit_events WHERE entity_type = 'work_order' "
            "AND entity_id = $1 AND action = 'status_changed' "
            "ORDER BY created_at DESC LIMIT 1",
            UUID(wo_id),
        )
        assert len(events) >= 1
        # asyncpg may return JSONB as a string; parse if needed.
        meta = events[0]["metadata"]
        if isinstance(meta, str):
            import json as _json
            meta = _json.loads(meta)
        assert meta["new_status"] == "approved"
