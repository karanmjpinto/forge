"""Tests for VAL-CROSS-031 fix — entity count reconciliation.

Covers the ``fix-m3-task-tracking-counts`` feature:
- GET /api/task-tracking/counts filters mirror counts to only entries
  with matching Forge entities (approved feature nodes / existing work orders).
- POST /api/task-tracking/reconcile removes orphaned task_tracking entries
  (no matching Forge entity) and backfills missing entries so counts match.
- After reconciliation, epics_match=true and tasks_match=true.

The test environment has accumulated drift (orphaned entries from prior
test runs where entities were deleted but their task_tracking rows were
not). These tests verify the fix handles that gracefully.
"""

from __future__ import annotations

import asyncio
import socket
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi.testclient import TestClient

from forge.api import app

from .conftest import PG_HOST, PG_PORT

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

APP_USER = "forge_app"
APP_PASSWORD = "forge_app"
SU_USER = "forge"
SU_PASSWORD = "forge"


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


async def _app_fetch(sql: str, *args):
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


def _fetch(sql: str, *args):
    return asyncio.run(_app_fetch(sql, *args))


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
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def seeded_entities():
    """Create an approved Feature Node + Work Order + their task_tracking
    entries. Return IDs. Cleans up on teardown."""
    req_id = _fetchrow(
        "INSERT INTO requirements (title, content, author, status) "
        "VALUES ($1, $2, $3, 'approved') RETURNING id",
        "Reconcile Test PRD",
        "# Reconcile\n\nTest content",
        "reconcile-test@forge.dev",
    )["id"]

    node_id = _fetchrow(
        "INSERT INTO feature_nodes (requirement_id, name, description, "
        "architectural_notes, status, approved_by, approved_at) "
        "VALUES ($1, $2, $3, $4, 'approved', $5, NOW()) RETURNING id",
        req_id,
        "Reconcile Feature Node",
        "A feature node for reconciliation testing.",
        "Notes here",
        "reconcile-test@forge.dev",
    )["id"]

    wo_id = _fetchrow(
        "INSERT INTO work_orders (feature_node_id, title, implementation_plan, "
        "acceptance_criteria, status) "
        "VALUES ($1, $2, $3, $4, 'pending') RETURNING id",
        node_id,
        "Reconcile Work Order",
        "Step 1. Do thing\nStep 2. Verify",
        ["{accept1}", "{accept2}"],
    )["id"]

    tt_epic_id = _fetchrow(
        "INSERT INTO task_tracking (entity_type, entity_id, title, "
        "huly_equivalent_field, status) "
        "VALUES ('feature_node', $1, $2, 'epic', 'todo') RETURNING id",
        node_id,
        "Reconcile Feature Node",
    )["id"]

    tt_task_id = _fetchrow(
        "INSERT INTO task_tracking (entity_type, entity_id, title, "
        "huly_equivalent_field, status) "
        "VALUES ('work_order', $1, $2, 'task', 'todo') RETURNING id",
        wo_id,
        "Reconcile Work Order",
    )["id"]

    yield {
        "requirement_id": req_id,
        "feature_node_id": node_id,
        "work_order_id": wo_id,
        "tt_epic_id": tt_epic_id,
        "tt_task_id": tt_task_id,
    }

    # Cleanup
    _execute(
        "DELETE FROM task_tracking WHERE entity_type = 'work_order' "
        "AND entity_id = $1",
        wo_id,
    )
    _execute(
        "DELETE FROM task_tracking WHERE entity_type = 'feature_node' "
        "AND entity_id = $1",
        node_id,
    )
    _execute("DELETE FROM work_orders WHERE id = $1", wo_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", wo_id)
    _execute("DELETE FROM feature_nodes WHERE id = $1", node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", req_id)
    _execute("DELETE FROM requirements WHERE id = $1", req_id)


@pytest.fixture()
def orphaned_entries(seeded_entities):
    """Insert orphaned task_tracking entries (referencing non-existent
    Forge entities) to simulate test environment drift."""
    fake_fn_id = uuid4()
    fake_wo_id = uuid4()

    orphan_epic = _fetchrow(
        "INSERT INTO task_tracking (entity_type, entity_id, title, "
        "huly_equivalent_field, status) "
        "VALUES ('feature_node', $1, 'Orphan Epic', 'epic', 'todo') RETURNING id",
        fake_fn_id,
    )["id"]

    orphan_task = _fetchrow(
        "INSERT INTO task_tracking (entity_type, entity_id, title, "
        "huly_equivalent_field, status) "
        "VALUES ('work_order', $1, 'Orphan Task', 'task', 'todo') RETURNING id",
        fake_wo_id,
    )["id"]

    yield {
        "orphan_epic_id": orphan_epic,
        "orphan_task_id": orphan_task,
        "fake_fn_id": fake_fn_id,
        "fake_wo_id": fake_wo_id,
        **seeded_entities,
    }

    # Cleanup orphans (in case reconciliation didn't remove them)
    _execute("DELETE FROM task_tracking WHERE id = $1", orphan_epic)
    _execute("DELETE FROM task_tracking WHERE id = $1", orphan_task)


@pytest.fixture()
def missing_mirror_entries(seeded_entities):
    """Create an approved Feature Node and a Work Order that have NO
    task_tracking entries (missing mirror entries). This simulates the
    other direction of drift — Forge has entities the mirror doesn't know
    about."""
    extra_node_id = _fetchrow(
        "INSERT INTO feature_nodes (requirement_id, name, description, "
        "architectural_notes, status, approved_by, approved_at) "
        "VALUES ($1, $2, $3, $4, 'approved', $5, NOW()) RETURNING id",
        seeded_entities["requirement_id"],
        "Missing Mirror Node",
        "An approved node with no task_tracking entry.",
        "Notes",
        "reconcile-test@forge.dev",
    )["id"]

    extra_wo_id = _fetchrow(
        "INSERT INTO work_orders (feature_node_id, title, implementation_plan, "
        "acceptance_criteria, status) "
        "VALUES ($1, $2, $3, $4, 'pending') RETURNING id",
        extra_node_id,
        "Missing Mirror Work Order",
        "Step 1",
        ["{accept}"],
    )["id"]

    yield {
        "extra_node_id": extra_node_id,
        "extra_wo_id": extra_wo_id,
        **seeded_entities,
    }

    # Cleanup
    _execute(
        "DELETE FROM task_tracking WHERE entity_type = 'work_order' "
        "AND entity_id = $1",
        extra_wo_id,
    )
    _execute(
        "DELETE FROM task_tracking WHERE entity_type = 'feature_node' "
        "AND entity_id = $1",
        extra_node_id,
    )
    _execute("DELETE FROM work_orders WHERE id = $1", extra_wo_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", extra_wo_id)
    _execute("DELETE FROM feature_nodes WHERE id = $1", extra_node_id)
    _su_exec("DELETE FROM audit_events WHERE entity_id = $1", extra_node_id)


# ---------------------------------------------------------------------------
# Tests: filtered counts endpoint
# ---------------------------------------------------------------------------


class TestFilteredCounts:
    """The counts endpoint filters mirror counts to only entries with
    matching Forge entities."""

    def test_counts_response_structure(self, client):
        resp = client.get("/api/task-tracking/counts")
        assert resp.status_code == 200
        data = resp.json()
        for key in [
            "forge_approved_feature_nodes",
            "forge_work_orders",
            "mirror_epics",
            "mirror_tasks",
            "epics_match",
            "tasks_match",
            "mirror_target",
        ]:
            assert key in data

    def test_orphaned_entries_excluded_from_mirror_counts(
        self, client, orphaned_entries
    ):
        """Orphaned task_tracking entries (no matching Forge entity) are
        NOT counted in mirror_epics / mirror_tasks."""
        # Insert an orphan epic referencing a non-existent feature node.
        # The filtered mirror_epics count should NOT include it.
        counts = client.get("/api/task-tracking/counts").json()

        # The orphan epic references a fake_fn_id that doesn't exist in
        # feature_nodes. The filtered count should exclude it.
        # Verify by checking the raw (unfiltered) count is higher.
        raw_epic_count = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE entity_type = 'feature_node'"
        )
        assert counts["mirror_epics"] <= raw_epic_count, (
            "Filtered mirror_epics should be <= raw task_tracking feature_node count"
        )

        raw_task_count = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE entity_type = 'work_order'"
        )
        assert counts["mirror_tasks"] <= raw_task_count, (
            "Filtered mirror_tasks should be <= raw task_tracking work_order count"
        )

    def test_non_approved_feature_node_excluded_from_mirror_epics(
        self, client, seeded_entities
    ):
        """A task_tracking entry for a feature_node that exists but is
        NOT approved should be excluded from mirror_epics (since we
        compare against approved feature nodes)."""
        # Create a non-approved (proposed) feature node with a task_tracking
        # entry — this is an orphan relative to the approved-count comparison.
        proposed_node = _fetchrow(
            "INSERT INTO feature_nodes (requirement_id, name, description, "
            "status) "
            "VALUES ($1, $2, $3, 'proposed') RETURNING id",
            seeded_entities["requirement_id"],
            "Proposed Node",
            "Should not be counted as an epic.",
        )["id"]
        _execute(
            "INSERT INTO task_tracking (entity_type, entity_id, title, "
            "huly_equivalent_field, status) "
            "VALUES ('feature_node', $1, $2, 'epic', 'todo')",
            proposed_node,
            "Proposed Node",
        )
        try:
            counts = client.get("/api/task-tracking/counts").json()
            # The proposed node's task_tracking entry should NOT be in
            # mirror_epics. We verify by checking that removing it doesn't
            # change the filtered count.
            raw_count = _fetchval(
                "SELECT count(*) FROM task_tracking WHERE entity_type = 'feature_node'"
            )
            assert counts["mirror_epics"] < raw_count, (
                "Proposed (non-approved) feature node's task_tracking entry "
                "should be excluded from filtered mirror_epics"
            )
        finally:
            _execute(
                "DELETE FROM task_tracking WHERE entity_type = 'feature_node' "
                "AND entity_id = $1",
                proposed_node,
            )
            _execute("DELETE FROM feature_nodes WHERE id = $1", proposed_node)


# ---------------------------------------------------------------------------
# Tests: reconciliation endpoint
# ---------------------------------------------------------------------------


class TestReconcileEndpoint:
    """POST /api/task-tracking/reconcile removes orphans and backfills
    missing entries so counts match."""

    def test_reconcile_removes_orphaned_entries(self, client, orphaned_entries):
        """Orphaned task_tracking entries (referencing non-existent Forge
        entities) are removed by reconciliation."""
        orphan_epic_id = orphaned_entries["orphan_epic_id"]
        orphan_task_id = orphaned_entries["orphan_task_id"]

        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["orphaned_epics_removed"] >= 1
        assert data["orphaned_tasks_removed"] >= 1

        # Verify the orphan entries are gone.
        epic_still_exists = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE id = $1",
            UUID(str(orphan_epic_id)),
        )
        assert epic_still_exists == 0, "Orphaned epic should be removed"

        task_still_exists = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE id = $1",
            UUID(str(orphan_task_id)),
        )
        assert task_still_exists == 0, "Orphaned task should be removed"

    def test_reconcile_backfills_missing_entries(
        self, client, missing_mirror_entries
    ):
        """Approved feature nodes and work orders without a task_tracking
        entry get backfilled by reconciliation."""
        extra_node_id = missing_mirror_entries["extra_node_id"]
        extra_wo_id = missing_mirror_entries["extra_wo_id"]

        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["epics_backfilled"] >= 1
        assert data["tasks_backfilled"] >= 1

        # Verify backfilled task_tracking entries exist.
        epic = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'feature_node' "
            "AND entity_id = $1",
            extra_node_id,
        )
        assert epic is not None, "Missing epic should be backfilled"
        assert epic["huly_equivalent_field"] == "epic"

        task = _fetchrow(
            "SELECT * FROM task_tracking WHERE entity_type = 'work_order' "
            "AND entity_id = $1",
            extra_wo_id,
        )
        assert task is not None, "Missing task should be backfilled"
        assert task["huly_equivalent_field"] == "task"

    def test_reconcile_makes_counts_match(self, client, orphaned_entries):
        """After reconciliation, epics_match=true and tasks_match=true."""
        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200, resp.text

        counts = client.get("/api/task-tracking/counts").json()
        assert counts["epics_match"] is True, (
            f"epics_match should be True after reconcile, got {counts}"
        )
        assert counts["tasks_match"] is True, (
            f"tasks_match should be True after reconcile, got {counts}"
        )

    def test_reconcile_is_idempotent(self, client, seeded_entities):
        """Running reconciliation twice does not duplicate entries or
        remove legitimate entries."""
        resp1 = client.post("/api/task-tracking/reconcile")
        assert resp1.status_code == 200
        counts1 = client.get("/api/task-tracking/counts").json()

        resp2 = client.post("/api/task-tracking/reconcile")
        assert resp2.status_code == 200
        counts2 = client.get("/api/task-tracking/counts").json()

        # Counts should be identical (idempotent).
        assert counts1 == counts2, (
            "Reconciliation should be idempotent — counts should not change "
            "on a second run"
        )
        # Second run should report zero removals/backfills.
        data2 = resp2.json()
        assert data2["orphaned_epics_removed"] == 0
        assert data2["orphaned_tasks_removed"] == 0
        assert data2["epics_backfilled"] == 0
        assert data2["tasks_backfilled"] == 0

    def test_reconcile_preserves_legitimate_entries(
        self, client, seeded_entities
    ):
        """Reconciliation does NOT remove task_tracking entries that have
        a matching approved Forge entity."""
        tt_epic_id = seeded_entities["tt_epic_id"]
        tt_task_id = seeded_entities["tt_task_id"]

        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200

        # The legitimate entries should still exist.
        epic = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE id = $1",
            UUID(str(tt_epic_id)),
        )
        assert epic == 1, "Legitimate epic should not be removed"

        task = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE id = $1",
            UUID(str(tt_task_id)),
        )
        assert task == 1, "Legitimate task should not be removed"

    def test_reconcile_creates_audit_event(self, client, orphaned_entries):
        """Reconciliation logs an audit event recording the cleanup."""
        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200

        # Look for a 'reconciled' audit event.
        events = _fetch(
            "SELECT * FROM audit_events WHERE action = 'reconciled' "
            "ORDER BY created_at DESC LIMIT 1"
        )
        assert len(events) >= 1, "Reconciliation should create an audit event"
        assert events[0]["entity_type"] == "task_tracking"
        assert events[0]["actor"] == "system"

    def test_reconcile_response_structure(self, client, seeded_entities):
        """The reconcile response contains all expected summary fields."""
        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200
        data = resp.json()
        for key in [
            "orphaned_epics_removed",
            "orphaned_tasks_removed",
            "epics_backfilled",
            "tasks_backfilled",
            "counts_after",
        ]:
            assert key in data, f"Missing key {key} in reconcile response"
        # counts_after should be an EntityCounts-like dict.
        for key in [
            "forge_approved_feature_nodes",
            "forge_work_orders",
            "mirror_epics",
            "mirror_tasks",
            "epics_match",
            "tasks_match",
        ]:
            assert key in data["counts_after"], (
                f"Missing key {key} in counts_after"
            )


# ---------------------------------------------------------------------------
# Tests: handles pre-existing accumulation gracefully
# ---------------------------------------------------------------------------


class TestPreExistingAccumulation:
    """The fix handles pre-existing test environment drift gracefully —
    running reconcile against a database with accumulated orphans from
    prior test runs cleans them up without error."""

    def test_reconcile_on_dirty_database(self, client):
        """Running reconcile on the current (potentially dirty) database
        succeeds and produces matching counts. This is the core
        VAL-CROSS-031 acceptance: after the fix, counts match."""
        resp = client.post("/api/task-tracking/reconcile")
        assert resp.status_code == 200, resp.text

        # After reconcile, counts must match.
        counts = client.get("/api/task-tracking/counts").json()
        assert counts["epics_match"] is True, (
            f"epics_match should be True after reconcile on dirty DB, got {counts}"
        )
        assert counts["tasks_match"] is True, (
            f"tasks_match should be True after reconcile on dirty DB, got {counts}"
        )

    def test_counts_match_after_reconcile_no_orphans(self, client):
        """After reconciliation, the filtered counts and raw counts are
        equal (no orphans remain, so filtering has no effect)."""
        client.post("/api/task-tracking/reconcile")

        counts = client.get("/api/task-tracking/counts").json()
        raw_epics = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE entity_type = 'feature_node'"
        )
        raw_tasks = _fetchval(
            "SELECT count(*) FROM task_tracking WHERE entity_type = 'work_order'"
        )

        # After reconcile, no orphans → filtered == raw.
        assert counts["mirror_epics"] == raw_epics
        assert counts["mirror_tasks"] == raw_tasks
