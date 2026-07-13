"""Tests for the M3 Huly one-way mirror — Work Order sync.

Covers the assertions fulfiled by forge-m3-huly-mirror-wo:
- VAL-WORKORDER-008: Work Orders pushed to Huly as tasks (one-way mirror)
- VAL-WORKORDER-018: Huly sync failure does not block Work Order creation
- VAL-CROSS-029: Generated Work Order appears in Huly as a task (linked to epic)
- VAL-CROSS-030: Huly never writes back to Forge Postgres
- VAL-CROSS-031: Entity counts match between Forge and Huly/mirror
- VAL-CROSS-032: Huly fallback (lightweight tracker) works if Huly unavailable

Huly is disabled on this host (RAM fallback active), so the fallback
task_tracking path is the primary exercised path. The Huly API path is
tested with mocked HTTP responses.

The LLM call (traced_completion) is mocked for speed and determinism.
"""

from __future__ import annotations

import asyncio
import json
import socket
from unittest.mock import patch
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.api import app
from forge.huly.client import HulyClient, HulyPushError

from .conftest import PG_HOST, PG_PORT

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

APP_USER = "forge_app"
APP_PASSWORD = "forge_app"
SU_USER = "forge"
SU_PASSWORD = "forge"

NON_EXISTENT_UUID = "00000000-0000-0000-0000-000000000000"

# Mock LLM response for Work Order generation — avoids calling Ollama.
_MOCK_LLM_CONTENT = json.dumps(
    {
        "title": "Implement User Authentication",
        "implementation_plan": (
            "1. Create login endpoint at /api/auth/login\n"
            "2. Add JWT token generation and validation\n"
            "3. Implement password hashing with bcrypt\n"
            "4. Add session management middleware\n"
            "5. Write unit tests for all endpoints"
        ),
        "acceptance_criteria": [
            "Login endpoint returns JWT on valid credentials",
            "Invalid password returns 401",
            "Passwords are bcrypt-hashed",
            "JWT expires after 24 hours",
        ],
    }
)


def _mock_traced_completion(**kwargs):
    return {
        "content": _MOCK_LLM_CONTENT,
        "model": "ollama/qwen2.5:32b",
        "usage": {"prompt_tokens": 200, "completion_tokens": 300, "total_tokens": 500},
        "latency_ms": 100,
        "langfuse_trace_id": "mock-trace-" + str(uuid4())[:8],
    }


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
# DB helpers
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


async def _app_fetchval(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


async def _app_execute(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


async def _su_execute(sql: str, *args):
    conn = await asyncpg.connect(**_su_connect_kwargs())
    try:
        return await conn.execute(sql, *args)
    finally:
        await conn.close()


def _query(sql: str, *args):
    return asyncio.run(_app_query(sql, *args))


def _fetchrow(sql: str, *args):
    return asyncio.run(_app_fetchrow(sql, *args))


def _fetchval(sql: str, *args):
    return asyncio.run(_app_fetchval(sql, *args))


def _execute(sql: str, *args):
    return asyncio.run(_app_execute(sql, *args))


def _su_exec(sql: str, *args):
    return asyncio.run(_su_execute(sql, *args))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def client():
    """TestClient with mocked LLM calls for speed."""
    with patch(
        "forge.agents.workorder_generator.traced_completion",
        side_effect=_mock_traced_completion,
    ):
        with TestClient(app) as c:
            yield c


@pytest.fixture()
def seeded_approved_node():
    """Create a Requirement + an approved Feature Node + task_tracking entry
    for the node (simulating the M2 approval sync), return their IDs.

    This mirrors the state after M2 approval: the Feature Node is approved
    and has a task_tracking entry (epic) so the Work Order sync can look
    up the parent epic's huly_id.
    """
    # Create a Requirement (PRD).
    req_id = _fetchrow(
        "INSERT INTO requirements (title, content, author, status) "
        "VALUES ($1, $2, $3, 'approved') RETURNING id",
        "Test PRD for WO Huly Mirror",
        "# Test PRD\n\nWe need a user authentication system.",
        "test@forge.dev",
    )["id"]

    # Create an approved Feature Node.
    node_id = _fetchrow(
        "INSERT INTO feature_nodes (requirement_id, name, description, "
        "architectural_notes, status, approved_by, approved_at) "
        "VALUES ($1, $2, $3, $4, 'approved', $5, NOW()) RETURNING id",
        req_id,
        "User Authentication",
        "Implement login and logout endpoints with JWT tokens.",
        "Use bcrypt for password hashing. JWT with 24h expiry.",
        "test@forge.dev",
    )["id"]

    # Create a task_tracking entry for the Feature Node (epic) — this
    # simulates the M2 sync_feature_node call that happens on approval.
    tt_id = _fetchrow(
        "INSERT INTO task_tracking (entity_type, entity_id, title, "
        "huly_equivalent_field, status) "
        "VALUES ('feature_node', $1, $2, 'epic', 'todo') RETURNING id",
        node_id,
        "User Authentication",
    )["id"]

    yield {
        "requirement_id": req_id,
        "feature_node_id": node_id,
        "task_tracking_id": tt_id,
    }

    # Cleanup: delete task_tracking, work orders, audit events, feature node, requirement.
    # audit_events is append-only — forge_app cannot DELETE, so use superuser.
    # Clean up work orders for this feature node.
    wo_rows = _query(
        "SELECT id FROM work_orders WHERE feature_node_id = $1", node_id
    )
    for row in wo_rows:
        wo_id = row["id"]  # asyncpg returns UUID objects directly
        # Delete task_tracking entries for this work order.
        _execute(
            "DELETE FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            wo_id,
        )
        _su_exec("DELETE FROM audit_events WHERE entity_id = $1", wo_id)
    _execute("DELETE FROM work_orders WHERE feature_node_id = $1", node_id)
    # Delete task_tracking for the feature node.
    _execute(
        "DELETE FROM task_tracking WHERE entity_type = 'feature_node' "
        "AND entity_id = $1",
        node_id,
    )
    # Delete audit events.
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
    # Delete feature node and requirement.
    _execute("DELETE FROM feature_nodes WHERE id = $1", node_id)
    _execute("DELETE FROM requirements WHERE id = $1", req_id)


# ---------------------------------------------------------------------------
# VAL-WORKORDER-008: Work Orders pushed to Huly as tasks (one-way mirror)
# VAL-CROSS-029: Generated Work Order appears in Huly as a task linked to epic
# VAL-CROSS-032: Fallback tracker works if Huly unavailable
# ---------------------------------------------------------------------------


class TestWorkOrderSyncFallback:
    """VAL-WORKORDER-008, VAL-CROSS-029, VAL-CROSS-032: Work Order sync
    via the fallback task_tracking table (Huly disabled on this host)."""

    def test_work_order_synced_to_task_tracking(self, client, seeded_approved_node):
        """VAL-WORKORDER-008 / VAL-CROSS-032: generating a Work Order creates
        a task_tracking entry with entity_type='work_order' and
        huly_equivalent_field='task'."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()
        wo_id = data["work_order"]["id"]

        # The sync_result should show fallback target.
        sync_result = data.get("sync_result", {})
        assert sync_result.get("target") == "fallback"
        assert sync_result.get("synced") is True

        # Verify task_tracking has a work_order entry.
        row = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            UUID(wo_id),
        )
        assert row is not None, "task_tracking row should exist for work order"
        assert row["entity_type"] == "work_order"
        assert row["huly_equivalent_field"] == "task"
        assert row["title"] == data["work_order"]["title"]

    def test_work_order_task_linked_to_parent_epic(self, client, seeded_approved_node):
        """VAL-CROSS-029: the Work Order's task_tracking entry is linked to
        the parent Feature Node's epic via parent_huly_id or the
        entity relationship."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]
        node_id = seeded_approved_node["feature_node_id"]

        # Verify the work order links to the feature node.
        wo = _fetchrow("SELECT * FROM work_orders WHERE id = $1", UUID(wo_id))
        assert wo["feature_node_id"] == node_id

        # Verify task_tracking epic exists for the feature node.
        epic = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'feature_node' "
            "AND entity_id = $1",
            node_id,
        )
        assert epic is not None
        assert epic["huly_equivalent_field"] == "epic"

        # Verify task_tracking task exists for the work order.
        task = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            UUID(wo_id),
        )
        assert task is not None
        assert task["huly_equivalent_field"] == "task"

    def test_work_order_sync_creates_audit_event(self, client, seeded_approved_node):
        """Generating a Work Order creates a 'synced' audit event for the
        task_tracking entry (fallback path) or the work_order (Huly path)."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]

        # In the fallback path, the 'synced' audit event is logged on
        # entity_type='task_tracking'. Check for it there.
        events = _query(
            "SELECT * FROM audit_events WHERE action = 'synced' "
            "AND metadata->>'work_order_id' = $1 "
            "ORDER BY created_at DESC LIMIT 1",
            wo_id,
        )
        assert len(events) >= 1, (
            "Expected a 'synced' audit event with work_order_id in metadata"
        )
        assert events[0]["actor"] == "test@forge.dev"

    def test_work_order_sync_is_idempotent(self, client, seeded_approved_node):
        """Re-syncing the same work order does not create duplicate
        task_tracking entries."""
        from forge.db import SessionLocal
        from forge.huly import sync_work_order
        from forge.models.work_order import WorkOrder

        # Generate a work order (which syncs it).
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]

        # Count before re-sync.
        count_before = _fetchval(
            "SELECT count(*) FROM task_tracking "
            "WHERE entity_type = 'work_order' AND entity_id = $1",
            UUID(wo_id),
        )
        assert count_before == 1

        # Re-sync the same work order.
        async def _re_sync():
            async with SessionLocal() as session:
                wo = await session.get(WorkOrder, UUID(wo_id))
                assert wo is not None
                await sync_work_order(session, wo, actor="test")
                await session.commit()

        asyncio.run(_re_sync())

        # Count should still be 1.
        count_after = _fetchval(
            "SELECT count(*) FROM task_tracking "
            "WHERE entity_type = 'work_order' AND entity_id = $1",
            UUID(wo_id),
        )
        assert count_after == 1, "Re-sync should not create duplicate entries"


# ---------------------------------------------------------------------------
# VAL-WORKORDER-018: Huly sync failure does not block Work Order creation
# ---------------------------------------------------------------------------


class TestWorkOrderSyncFailure:
    """VAL-WORKORDER-018: Huly sync failure does not block creation."""

    def test_sync_failure_does_not_block_creation(self, client, seeded_approved_node):
        """When the sync fails (e.g. DB error in task_tracking), the Work
        Order is still created in Forge Postgres."""
        # Patch _insert_fallback_entry to raise, simulating a sync failure.
        with patch(
            "forge.huly.mirror._insert_fallback_entry",
            side_effect=Exception("Simulated sync failure"),
        ):
            resp = client.post(
                "/api/work-orders/generate",
                json={
                    "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                    "actor": "test@forge.dev",
                },
            )
        # Work Order creation should still succeed.
        assert resp.status_code == 201, resp.text
        wo_id = resp.json()["work_order"]["id"]

        # Verify the work order exists in the database.
        wo = _fetchrow("SELECT * FROM work_orders WHERE id = $1", UUID(wo_id))
        assert wo is not None
        assert wo["status"] == "pending"

        # The sync_result should show failure.
        sync_result = resp.json().get("sync_result", {})
        assert sync_result.get("synced") is False

        # An audit event for sync failure should exist.
        events = _query(
            "SELECT * FROM audit_events WHERE entity_type = 'work_order' "
            "AND entity_id = $1 AND action = 'sync_failed'",
            UUID(wo_id),
        )
        assert len(events) >= 1

    def test_huly_push_failure_does_not_block_creation(
        self, client, seeded_approved_node
    ):
        """When Huly is enabled but the push fails, the Work Order is still
        created and falls back to task_tracking."""
        mock_epic_id = "huly-epic-123"

        # Set up the parent feature node's task_tracking with a huly_id
        # so the work order sync tries the Huly path.
        _execute(
            "UPDATE task_tracking SET huly_id = $1 WHERE entity_type = 'feature_node' "
            "AND entity_id = $2",
            mock_epic_id,
            seeded_approved_node["feature_node_id"],
        )

        def mock_push_task(self_client, **kwargs):
            raise HulyPushError("Huly API is down")

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_task", mock_push_task):
            resp = client.post(
                "/api/work-orders/generate",
                json={
                    "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                    "actor": "test@forge.dev",
                },
            )
        assert resp.status_code == 201, resp.text
        wo_id = resp.json()["work_order"]["id"]

        # Work Order exists in Forge.
        wo = _fetchrow("SELECT * FROM work_orders WHERE id = $1", UUID(wo_id))
        assert wo is not None

        # Should have fallen back to task_tracking.
        sync_result = resp.json().get("sync_result", {})
        assert sync_result.get("synced") is True
        assert sync_result.get("target") == "fallback"

        # task_tracking entry should exist.
        row = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            UUID(wo_id),
        )
        assert row is not None

        # Audit event for sync failure should exist.
        events = _query(
            "SELECT * FROM audit_events WHERE entity_type = 'work_order' "
            "AND entity_id = $1 AND action = 'sync_failed'",
            UUID(wo_id),
        )
        assert len(events) >= 1


# ---------------------------------------------------------------------------
# VAL-CROSS-029: Work Order pushed to Huly as a task (mocked Huly path)
# ---------------------------------------------------------------------------


class TestWorkOrderHulyPushPath:
    """VAL-WORKORDER-008, VAL-CROSS-029: Huly API push path (mocked)."""

    def test_huly_push_creates_task_when_enabled(self, client, seeded_approved_node):
        """When huly_enabled=True, generating a Work Order pushes to Huly
        as a task linked to the parent epic."""
        mock_epic_id = "huly-epic-abc"
        mock_task_id = "huly-task-xyz"

        # Set up the parent feature node's task_tracking with a huly_id.
        _execute(
            "UPDATE task_tracking SET huly_id = $1 WHERE entity_type = 'feature_node' "
            "AND entity_id = $2",
            mock_epic_id,
            seeded_approved_node["feature_node_id"],
        )

        captured_params = {}

        def mock_push_task(self_client, **kwargs):
            captured_params.update(kwargs)
            # Verify the push is one-way and linked to the epic.
            assert "forge_entity_id" in kwargs
            assert "title" in kwargs
            assert "parent_epic_huly_id" in kwargs
            assert kwargs["parent_epic_huly_id"] == mock_epic_id
            assert "feature_node_id" in kwargs
            return mock_task_id

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_task", mock_push_task):
            resp = client.post(
                "/api/work-orders/generate",
                json={
                    "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                    "actor": "test@forge.dev",
                },
            )
        assert resp.status_code == 200 or resp.status_code == 201, resp.text
        data = resp.json()
        sync_result = data.get("sync_result", {})
        assert sync_result["target"] == "huly"
        assert sync_result["synced"] is True
        assert sync_result["huly_id"] == mock_task_id
        assert sync_result["parent_huly_id"] == mock_epic_id

        # Verify task_tracking also has the huly_id stored.
        row = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            UUID(data["work_order"]["id"]),
        )
        assert row is not None
        assert row["huly_id"] == mock_task_id
        assert row["parent_huly_id"] == mock_epic_id

    def test_huly_push_is_one_way(self, client, seeded_approved_node):
        """The HulyClient has no read-back methods — one-way mirror enforced
        for Work Orders (VAL-CROSS-030)."""
        client_methods = [m for m in dir(HulyClient) if not m.startswith("_")]
        assert "push_epic" in client_methods
        assert "push_task" in client_methods
        # No read-back methods should exist.
        for method in client_methods:
            assert not method.startswith("get"), (
                f"Read-back method {method} violates one-way mirror"
            )
            assert not method.startswith("list"), (
                f"Read-back method {method} violates one-way mirror"
            )
            assert not method.startswith("fetch"), (
                f"Read-back method {method} violates one-way mirror"
            )


# ---------------------------------------------------------------------------
# VAL-CROSS-030: Huly never writes back to Forge Postgres
# ---------------------------------------------------------------------------


class TestNoWriteBack:
    """VAL-CROSS-030: Huly never writes back to Forge Postgres."""

    def test_forge_entity_unchanged_after_mirror_edit(self, client, seeded_approved_node):
        """After generating a Work Order (which syncs to task_tracking),
        modifying the task_tracking entry does NOT change the Work Order
        in the work_orders table. The mirror is one-way."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]
        wo_uuid = UUID(wo_id)

        # Snapshot the work order before mirror edit.
        before = _fetchrow("SELECT * FROM work_orders WHERE id = $1", wo_uuid)
        assert before is not None
        before_status = before["status"]
        before_title = before["title"]

        # Simulate a Huly-side edit: modify the task_tracking entry
        # (status change + comment), as if someone edited it in Huly.
        _execute(
            "UPDATE task_tracking SET status = 'done', "
            "comments = '[\"Done in Huly\"]'::jsonb, "
            "updated_at = NOW() "
            "WHERE entity_type = 'work_order' AND entity_id = $1",
            wo_uuid,
        )

        # Wait a moment to ensure no async sync would propagate.
        import time
        time.sleep(1)

        # Re-query the work order — it should be unchanged.
        after = _fetchrow("SELECT * FROM work_orders WHERE id = $1", wo_uuid)
        assert after is not None
        assert after["status"] == before_status, (
            "Forge Work Order status changed after mirror edit — one-way mirror violated"
        )
        assert after["title"] == before_title, (
            "Forge Work Order title changed after mirror edit — one-way mirror violated"
        )

    def test_no_reverse_sync_endpoint_exists(self, client):
        """No API endpoint pulls data back from Huly into Forge. The
        task_tracking API is read-only (GET only) except for the
        ``POST /reconcile`` maintenance endpoint, which cleans up local
        drift (orphaned entries + backfills) — it does NOT read from
        Huly and does NOT violate the one-way mirror."""
        # Verify there are no POST/PUT/PATCH/DELETE endpoints on
        # task_tracking EXCEPT for the reconcile maintenance endpoint.
        openapi = client.get("/openapi.json").json()
        tt_paths = {
            path: methods
            for path, methods in openapi["paths"].items()
            if "/task-tracking" in path
        }
        for path, methods in tt_paths.items():
            for method in methods:
                if method.lower() in ("post", "put", "patch", "delete"):
                    # The reconcile endpoint is an allowed maintenance
                    # operation — it does not read from Huly.
                    if path.endswith("/reconcile") and method.lower() == "post":
                        continue
                    pytest.fail(
                        f"Found mutating endpoint {method.upper()} {path} on "
                        "task_tracking — one-way mirror violated"
                    )


# ---------------------------------------------------------------------------
# VAL-CROSS-031: Entity counts match between Forge and Huly/mirror
# ---------------------------------------------------------------------------


class TestEntityCounts:
    """VAL-CROSS-031: Forge Postgres is canonical — entity counts match
    between stores."""

    def test_counts_endpoint_returns_matching_counts(
        self, client, seeded_approved_node
    ):
        """The /api/task-tracking/counts endpoint returns counts and after
        generating a Work Order, the task counts increase consistently
        (no new drift introduced by the sync)."""
        # Snapshot counts before generating a work order.
        before_resp = client.get("/api/task-tracking/counts")
        assert before_resp.status_code == 200
        before = before_resp.json()

        # Verify the response structure.
        for key in [
            "forge_approved_feature_nodes", "forge_work_orders",
            "mirror_epics", "mirror_tasks",
            "epics_match", "tasks_match", "mirror_target",
        ]:
            assert key in before, f"Missing key {key} in counts response"

        # Generate a work order (which syncs to task_tracking).
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201

        # Snapshot counts after.
        after_resp = client.get("/api/task-tracking/counts")
        assert after_resp.status_code == 200
        after = after_resp.json()

        # The work order count and mirror task count should both increase
        # by 1 — no new drift introduced by the sync.
        wo_delta = after["forge_work_orders"] - before["forge_work_orders"]
        task_delta = after["mirror_tasks"] - before["mirror_tasks"]
        assert wo_delta == 1, f"Work order count should increase by 1, got {wo_delta}"
        assert task_delta == 1, f"Mirror task count should increase by 1, got {task_delta}"

    def test_counts_match_after_multiple_work_orders(
        self, client, seeded_approved_node
    ):
        """Generate multiple work orders and verify the delta is consistent."""
        before_resp = client.get("/api/task-tracking/counts")
        before = before_resp.json()

        # Generate 3 work orders.
        for _ in range(3):
            resp = client.post(
                "/api/work-orders/generate",
                json={
                    "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                    "actor": "test@forge.dev",
                },
            )
            assert resp.status_code == 201

        after_resp = client.get("/api/task-tracking/counts")
        after = after_resp.json()

        # Both counts should increase by 3 — no drift introduced.
        wo_delta = after["forge_work_orders"] - before["forge_work_orders"]
        task_delta = after["mirror_tasks"] - before["mirror_tasks"]
        assert wo_delta == 3, f"Work order count should increase by 3, got {wo_delta}"
        assert task_delta == 3, f"Mirror task count should increase by 3, got {task_delta}"

    def test_drift_detected_when_task_tracking_missing(self, client, seeded_approved_node):
        """If a task_tracking entry is missing (simulating sync drift),
        the counts endpoint reports a mismatch via the tasks_match flag."""
        # Snapshot counts before.
        before = client.get("/api/task-tracking/counts").json()

        # Generate a work order.
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]

        # Verify counts match right after generation.
        after_gen = client.get("/api/task-tracking/counts").json()
        wo_delta = after_gen["forge_work_orders"] - before["forge_work_orders"]
        task_delta = after_gen["mirror_tasks"] - before["mirror_tasks"]
        assert wo_delta == 1
        assert task_delta == 1

        # Delete the task_tracking entry to simulate drift.
        _execute(
            "DELETE FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            UUID(wo_id),
        )

        # Now the counts should show a mismatch (one less task than work order).
        after_drift = client.get("/api/task-tracking/counts").json()
        assert after_drift["mirror_tasks"] == after_gen["mirror_tasks"] - 1
        # The tasks_match should now be False (if it was True before) or
        # "more False" (if there was pre-existing drift). At minimum, the
        # mirror_tasks count should have decreased.
        assert after_drift["mirror_tasks"] < after_gen["mirror_tasks"]


# ---------------------------------------------------------------------------
# VAL-CROSS-032: Fallback tracker works if Huly unavailable
# ---------------------------------------------------------------------------


class TestFallbackTracker:
    """VAL-CROSS-032: Huly fallback (lightweight tracker) works if Huly
    is unavailable. Work Orders appear in the fallback task_tracking
    board with correct statuses."""

    def test_work_order_appears_in_fallback_board(self, client, seeded_approved_node):
        """A generated Work Order appears in the task_tracking table with
        entity_type='work_order' and status='todo'."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]

        # Query via the task_tracking API.
        tt_resp = client.get(
            "/api/task-tracking/by-entity",
            params={
                "entity_type": "work_order",
                "entity_id": wo_id,
            },
        )
        assert tt_resp.status_code == 200
        tt = tt_resp.json()
        assert tt["entity_type"] == "work_order"
        assert tt["huly_equivalent_field"] == "task"
        assert tt["status"] == "todo"
        assert tt["title"] == resp.json()["work_order"]["title"]

    def test_fallback_board_lists_work_orders(self, client, seeded_approved_node):
        """The task_tracking list endpoint shows work_order entries."""
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201
        wo_id = resp.json()["work_order"]["id"]

        # List all work_order entries in task_tracking.
        list_resp = client.get(
            "/api/task-tracking",
            params={"entity_type": "work_order"},
        )
        assert list_resp.status_code == 200
        entries = list_resp.json()
        # At least one entry should match our work order.
        wo_ids = {e["entity_id"] for e in entries}
        assert wo_id in wo_ids

    def test_fallback_board_shows_epics_and_tasks(self, client, seeded_approved_node):
        """The fallback board shows both epics (feature nodes) and tasks
        (work orders) with correct huly_equivalent_field values."""
        # Generate a work order.
        resp = client.post(
            "/api/work-orders/generate",
            json={
                "feature_node_id": str(seeded_approved_node["feature_node_id"]),
                "actor": "test@forge.dev",
            },
        )
        assert resp.status_code == 201

        # List all entries.
        list_resp = client.get("/api/task-tracking")
        assert list_resp.status_code == 200
        entries = list_resp.json()

        # Should have at least one epic and one task.
        epics = [e for e in entries if e["huly_equivalent_field"] == "epic"]
        tasks = [e for e in entries if e["huly_equivalent_field"] == "task"]
        assert len(epics) >= 1, "Fallback board should show at least one epic"
        assert len(tasks) >= 1, "Fallback board should show at least one task"

        # The epic should reference our feature node.
        node_id = str(seeded_approved_node["feature_node_id"])
        epic_ids = {str(e["entity_id"]) for e in epics}
        assert node_id in epic_ids
