"""Tests for the M2 Huly one-way mirror — Feature Node sync.

Covers the assertions fulfiled by forge-m2-huly-mirror:
- VAL-BLUEPRINT-008: Approved Feature Nodes pushed to Huly as epics (one-way)
- VAL-BLUEPRINT-018: Huly sync failure does not block approval
- VAL-BLUEPRINT-019: Fallback task tracker works if Huly unavailable
- VAL-CROSS-028: Approved Feature Node appears in Huly as an epic

Huly is disabled on this host (RAM fallback active), so the fallback
task_tracking path is the primary exercised path. The Huly API path is
tested with mocked HTTP responses.

Most tests mock the LLM extraction call (traced_completion) for speed and
determinism, then exercise the approve endpoint which triggers the mirror
sync.
"""

from __future__ import annotations

import json
import socket
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from forge.api import app
from forge.huly.client import HulyClient, HulyPushError

from .conftest import PG_HOST, PG_PORT

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

APP_USER = "forge_app"
APP_PASSWORD = "forge_app"

MOCK_LLM_RESPONSE = json.dumps(
    {
        "features": [
            {
                "name": "User Auth",
                "description": "User registration, login, and session management.",
                "architectural_notes": "JWT-based auth with bcrypt password hashing.",
                "dependencies": [],
                "children": [
                    {
                        "name": "Password Reset",
                        "description": "Email-based password reset flow.",
                        "architectural_notes": "Token with 1-hour expiry.",
                        "dependencies": ["User Auth"],
                        "children": [],
                    }
                ],
            },
            {
                "name": "Admin Dashboard",
                "description": "Admin interface for user management.",
                "architectural_notes": "React admin panel with RBAC.",
                "dependencies": ["User Auth"],
                "children": [],
            },
        ]
    }
)


def _mock_traced_completion(**kwargs):
    return {
        "content": MOCK_LLM_RESPONSE,
        "model": "ollama/qwen2.5:32b",
        "usage": {"prompt_tokens": 200, "completion_tokens": 300, "total_tokens": 500},
        "latency_ms": 1500,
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


async def _app_fetchrow(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchrow(sql, *args)
    finally:
        await conn.close()


async def _app_fetch(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


async def _app_fetchval(sql: str, *args):
    conn = await asyncpg.connect(**_app_connect_kwargs())
    try:
        return await conn.fetchval(sql, *args)
    finally:
        await conn.close()


async def app_fetchrow(sql: str, *args):
    return await _app_fetchrow(sql, *args)


async def app_fetch(sql: str, *args):
    return await _app_fetch(sql, *args)


async def app_fetchval(sql: str, *args):
    return await _app_fetchval(sql, *args)


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


VALID_PRD = {
    "title": "Test PRD for Huly Mirror",
    "content": """\
# Test PRD

## Overview
We need to build a user management system with authentication, profile
management, and admin controls. The system should support role-based access
control, password reset flows, and audit logging.

## Goals
- Secure user authentication
- Profile management
- Role-based access control
""",
    "author": "test-pm@forge.local",
    "structured_fields": {
        "goals": ["Secure authentication", "Profile management", "RBAC"],
        "non_goals": ["Social login"],
        "success_metrics": ["99.9% uptime"],
        "constraints": ["Must use Postgres"],
    },
}


async def _create_prd(client: AsyncClient, prd: dict | None = None) -> dict:
    payload = prd or VALID_PRD
    resp = await client.post("/api/requirements", json=payload)
    assert resp.status_code == 201, f"PRD creation failed: {resp.text}"
    return resp.json()


@pytest.fixture
async def mock_llm():
    with patch(
        "forge.extraction.feature_extractor.traced_completion",
        side_effect=_mock_traced_completion,
    ):
        yield


async def _extract_and_approve(
    client: AsyncClient, prd_id: str, approver: str = "test-approver@forge.local"
) -> dict:
    """Helper: extract feature nodes from a PRD and approve them.

    Returns the approval response JSON.
    """
    extract_resp = await client.post(
        "/api/feature-nodes/extract", json={"requirement_id": prd_id}
    )
    assert extract_resp.status_code == 200, f"Extraction failed: {extract_resp.text}"
    thread_id = extract_resp.json()["thread_id"]

    approve_resp = await client.post(
        "/api/feature-nodes/approve",
        json={"thread_id": thread_id, "approver": approver},
    )
    assert approve_resp.status_code == 200, f"Approval failed: {approve_resp.text}"
    return approve_resp.json()


# ===========================================================================
# VAL-BLUEPRINT-019: Fallback task tracker works if Huly unavailable
# (Huly is disabled on this host — fallback path is the default)
# ===========================================================================


class TestFallbackTaskTracker:
    """VAL-BLUEPRINT-019: Approved Feature Nodes recorded in task_tracking."""

    async def test_approved_node_appears_in_task_tracking(self, client, mock_llm):
        """Approving a Feature Node creates a task_tracking entry with
        entity_type='feature_node'."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        committed_ids = approval["committed_node_ids"]
        assert len(committed_ids) >= 1

        # Verify via the task-tracking API.
        resp = await client.get("/api/task-tracking?entity_type=feature_node")
        assert resp.status_code == 200
        entries = resp.json()
        tt_entity_ids = {e["entity_id"] for e in entries}
        assert any(
            cid in tt_entity_ids for cid in committed_ids
        ), "Approved Feature Node should appear in task_tracking"

    async def test_task_tracking_entry_has_epic_huly_equivalent(self, client, mock_llm):
        """task_tracking entry for a feature_node has huly_equivalent_field='epic'."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        first_node_id = approval["committed_node_ids"][0]

        resp = await client.get(
            "/api/task-tracking/by-entity",
            params={"entity_type": "feature_node", "entity_id": first_node_id},
        )
        assert resp.status_code == 200
        entry = resp.json()
        assert entry["huly_equivalent_field"] == "epic"
        assert entry["entity_type"] == "feature_node"
        assert entry["entity_id"] == first_node_id

    async def test_task_tracking_title_matches_feature_node_name(self, client, mock_llm):
        """task_tracking entry title matches the Feature Node name."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        first_node_id = approval["committed_node_ids"][0]

        # Get the feature node name
        node_resp = await client.get(f"/api/feature-nodes/{first_node_id}")
        assert node_resp.status_code == 200
        node_name = node_resp.json()["name"]

        # Check task_tracking title
        tt_resp = await client.get(
            "/api/task-tracking/by-entity",
            params={"entity_type": "feature_node", "entity_id": first_node_id},
        )
        assert tt_resp.status_code == 200
        assert tt_resp.json()["title"] == node_name

    async def test_fallback_entry_persisted_in_postgres(self, client, mock_llm):
        """Direct DB query confirms task_tracking row exists."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        first_node_id = approval["committed_node_ids"][0]

        row = await app_fetchrow(
            "SELECT entity_type, entity_id, title, huly_equivalent_field "
            "FROM task_tracking WHERE entity_id = $1 AND entity_type = 'feature_node'",
            first_node_id,
        )
        assert row is not None, "task_tracking row should exist for approved feature node"
        assert row["entity_type"] == "feature_node"
        assert row["huly_equivalent_field"] == "epic"

    async def test_approval_response_includes_sync_results(self, client, mock_llm):
        """The approval response includes sync_results showing the mirror target."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        assert "sync_results" in approval
        sync_results = approval["sync_results"]
        assert len(sync_results) >= 1
        for sr in sync_results:
            assert sr["target"] == "fallback"
            assert sr["synced"] is True

    async def test_fallback_is_idempotent(self, client, mock_llm):
        """Re-approving (re-syncing) the same node does not create duplicates."""
        from forge.db import SessionLocal
        from forge.huly.mirror import sync_feature_node
        from forge.models.feature_node import FeatureNode

        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        first_node_id = approval["committed_node_ids"][0]

        # Count task_tracking entries for this node before re-sync
        count_before = await app_fetchval(
            "SELECT count(*) FROM task_tracking"
            " WHERE entity_id = $1 AND entity_type = 'feature_node'",
            first_node_id,
        )
        assert count_before == 1

        # Re-sync the same node
        async with SessionLocal() as session:
            node = await session.get(FeatureNode, first_node_id)
            assert node is not None
            await sync_feature_node(session, node, actor="test")
            await session.commit()

        # Count should still be 1 (idempotent update, not duplicate)
        count_after = await app_fetchval(
            "SELECT count(*) FROM task_tracking"
            " WHERE entity_id = $1 AND entity_type = 'feature_node'",
            first_node_id,
        )
        assert count_after == 1, "Re-sync should not create duplicate task_tracking entries"


# ===========================================================================
# VAL-BLUEPRINT-008: Approved Feature Nodes pushed to Huly as epics (one-way)
# VAL-CROSS-028: Approved Feature Node appears in Huly as an epic
# (Tested with Huly enabled via mocked HTTP — Huly is disabled on this host)
# ===========================================================================


class TestHulyPushPath:
    """VAL-BLUEPRINT-008, VAL-CROSS-028: Huly API push path (mocked)."""

    async def test_huly_push_creates_epic_when_enabled(self, client, mock_llm):
        """When huly_enabled=True, approving a node pushes to Huly as an epic."""
        prd = await _create_prd(client)

        # Extract first (without Huly enabled)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        assert extract_resp.status_code == 200
        thread_id = extract_resp.json()["thread_id"]

        # Mock the Huly client to return a fake epic ID, and enable Huly
        mock_epic_id = "huly-epic-" + str(uuid4())[:8]

        def mock_push_epic(self_client, **kwargs):
            # Verify the push is one-way (no read-back) and has correct fields
            assert "forge_entity_id" in kwargs
            assert "title" in kwargs
            assert "description" in kwargs
            assert "requirement_id" in kwargs
            return mock_epic_id

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", mock_push_epic):
            approve_resp = await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "huly-test@forge.local"},
            )
        assert approve_resp.status_code == 200
        approval = approve_resp.json()
        assert approval["status"] == "approved"
        sync_results = approval["sync_results"]
        assert len(sync_results) >= 1
        assert sync_results[0]["target"] == "huly"
        assert sync_results[0]["synced"] is True
        assert sync_results[0]["huly_id"] == mock_epic_id

    async def test_huly_push_is_one_way(self, client, mock_llm):
        """The HulyClient has no read-back methods — one-way mirror enforced."""
        # Verify the HulyClient class has only push methods, no read methods.
        client_methods = [m for m in dir(HulyClient) if not m.startswith("_")]
        assert "push_epic" in client_methods
        assert "push_task" in client_methods
        # No read-back methods should exist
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

    async def test_huly_push_includes_forge_feature_node_id(self, client, mock_llm):
        """The Huly epic metadata references the Forge Feature Node ID."""
        prd = await _create_prd(client)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        thread_id = extract_resp.json()["thread_id"]

        captured_params: dict = {}

        def mock_push_epic(self_client, **kwargs):
            captured_params.update(kwargs)
            return "huly-epic-test-123"

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", mock_push_epic):
            await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "huly-test@forge.local"},
            )

        assert "forge_entity_id" in captured_params
        # The forge_entity_id should be one of the committed node IDs
        approval_resp = await client.get(f"/api/feature-nodes?requirement_id={prd['id']}")
        node_ids = {n["id"] for n in approval_resp.json()}
        assert str(captured_params["forge_entity_id"]) in node_ids


# ===========================================================================
# VAL-BLUEPRINT-018: Huly sync failure does not block approval
# ===========================================================================


class TestSyncFailureDoesNotBlock:
    """VAL-BLUEPRINT-018: Huly sync failure is logged but does not block
    approval or roll back the Forge transaction."""

    async def test_huly_failure_does_not_block_approval(self, client, mock_llm):
        """When Huly push fails, the Feature Node is still approved in Forge."""
        prd = await _create_prd(client)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        thread_id = extract_resp.json()["thread_id"]

        def mock_push_epic_fails(self_client, **kwargs):
            raise HulyPushError("Huly API is down (mocked)")

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", mock_push_epic_fails):
            approve_resp = await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "fail-test@forge.local"},
            )

        # Approval should still succeed (200, not 500)
        assert approve_resp.status_code == 200, (
            f"Approval should succeed even when Huly fails, got {approve_resp.status_code}: "
            f"{approve_resp.text}"
        )
        approval = approve_resp.json()
        assert approval["status"] == "approved"
        assert len(approval["committed_node_ids"]) >= 1

        # The nodes should be committed to Postgres with status='approved'
        for node_id in approval["committed_node_ids"]:
            node_resp = await client.get(f"/api/feature-nodes/{node_id}")
            assert node_resp.status_code == 200
            assert node_resp.json()["status"] == "approved"

    async def test_huly_failure_falls_back_to_task_tracking(self, client, mock_llm):
        """When Huly push fails, the fallback task_tracking table is used."""
        prd = await _create_prd(client)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        thread_id = extract_resp.json()["thread_id"]

        def mock_push_epic_fails(self_client, **kwargs):
            raise HulyPushError("Connection refused")

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", mock_push_epic_fails):
            approve_resp = await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "fail-test@forge.local"},
            )

        assert approve_resp.status_code == 200
        approval = approve_resp.json()
        first_node_id = approval["committed_node_ids"][0]

        # Should have fallen back to task_tracking
        tt_resp = await client.get(
            "/api/task-tracking/by-entity",
            params={"entity_type": "feature_node", "entity_id": first_node_id},
        )
        assert tt_resp.status_code == 200
        assert tt_resp.json()["huly_equivalent_field"] == "epic"

    async def test_huly_failure_logs_sync_failed_audit_event(self, client, mock_llm):
        """Huly sync failure creates an audit event with action='sync_failed'."""
        prd = await _create_prd(client)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        thread_id = extract_resp.json()["thread_id"]

        def mock_push_epic_fails(self_client, **kwargs):
            raise HulyPushError("Mocked Huly failure")

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", mock_push_epic_fails):
            await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "audit-test@forge.local"},
            )

        # Check audit_events for sync_failed
        rows = await app_fetch(
            "SELECT action, metadata FROM audit_events "
            "WHERE action = 'sync_failed' ORDER BY created_at DESC LIMIT 5"
        )
        assert len(rows) >= 1, "sync_failed audit event should be logged"
        assert rows[0]["action"] == "sync_failed"

    async def test_huly_success_logs_synced_audit_event(self, client, mock_llm):
        """Huly sync success creates an audit event with action='synced'."""
        prd = await _create_prd(client)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        thread_id = extract_resp.json()["thread_id"]

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", return_value="huly-epic-audit-test"):
            await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "audit-test@forge.local"},
            )

        rows = await app_fetch(
            "SELECT action, metadata FROM audit_events "
            "WHERE action = 'synced' AND metadata->>'mirror_target' = 'huly' "
            "ORDER BY created_at DESC LIMIT 5"
        )
        assert len(rows) >= 1, "synced audit event with mirror_target='huly' should be logged"

    async def test_fallback_success_logs_synced_audit_event(self, client, mock_llm):
        """Fallback sync success creates an audit event with action='synced'."""
        prd = await _create_prd(client)
        await _extract_and_approve(client, prd["id"])

        rows = await app_fetch(
            "SELECT action, metadata FROM audit_events "
            "WHERE action = 'synced' AND metadata->>'mirror_target' = 'fallback' "
            "ORDER BY created_at DESC LIMIT 5"
        )
        assert len(rows) >= 1, "synced audit event with mirror_target='fallback' should be logged"


# ===========================================================================
# VAL-CROSS-028: Approved Feature Node appears in Huly as an epic
# (Verified via the fallback task_tracking table on this host, and via
#  mocked Huly client for the Huly-enabled path)
# ===========================================================================


class TestCross028EpicMirror:
    """VAL-CROSS-028: Approved Feature Node appears as an epic in the mirror."""

    async def test_approved_node_title_matches_mirror_entry(self, client, mock_llm):
        """The mirror entry title matches the Feature Node name (epic title)."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        first_node_id = approval["committed_node_ids"][0]

        node_resp = await client.get(f"/api/feature-nodes/{first_node_id}")
        node_name = node_resp.json()["name"]

        tt_resp = await client.get(
            "/api/task-tracking/by-entity",
            params={"entity_type": "feature_node", "entity_id": first_node_id},
        )
        assert tt_resp.status_code == 200
        assert tt_resp.json()["title"] == node_name

    async def test_all_approved_nodes_have_mirror_entries(self, client, mock_llm):
        """Every approved Feature Node has a corresponding task_tracking entry."""
        prd = await _create_prd(client)
        approval = await _extract_and_approve(client, prd["id"])
        committed_ids = approval["committed_node_ids"]

        for node_id in committed_ids:
            tt_resp = await client.get(
                "/api/task-tracking/by-entity",
                params={"entity_type": "feature_node", "entity_id": node_id},
            )
            assert tt_resp.status_code == 200, (
                f"Feature node {node_id} should have a task_tracking entry"
            )

    async def test_mirror_entry_created_after_approval(self, client, mock_llm):
        """The task_tracking entry is created AFTER the approval."""
        prd = await _create_prd(client)

        # Before approval: no task_tracking entry
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        extract_resp.json()["thread_id"]

        # No nodes committed yet, so no task_tracking entries for this PRD
        list_resp = await client.get("/api/feature-nodes?requirement_id={}".format(prd["id"]))
        assert list_resp.json() == []

        # After approval: task_tracking entries exist
        approval = await _extract_and_approve(client, prd["id"])
        first_node_id = approval["committed_node_ids"][0]

        tt_resp = await client.get(
            "/api/task-tracking/by-entity",
            params={"entity_type": "feature_node", "entity_id": first_node_id},
        )
        assert tt_resp.status_code == 200

    async def test_huly_enabled_path_creates_huly_epic(self, client, mock_llm):
        """With Huly enabled (mocked), the epic is created in Huly with
        the Feature Node's title."""
        prd = await _create_prd(client)
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        thread_id = extract_resp.json()["thread_id"]

        captured: dict = {}

        def mock_push_epic(self_client, **kwargs):
            captured.update(kwargs)
            return "huly-epic-cross-028"

        with patch("forge.config.settings.huly_enabled", True), \
             patch.object(HulyClient, "push_epic", mock_push_epic):
            approve_resp = await client.post(
                "/api/feature-nodes/approve",
                json={"thread_id": thread_id, "approver": "cross028@forge.local"},
            )

        assert approve_resp.status_code == 200
        assert captured.get("title"), "Huly epic should have a title"
        # The title should match one of the feature node names
        nodes_resp = await client.get(f"/api/feature-nodes?requirement_id={prd['id']}")
        node_names = {n["name"] for n in nodes_resp.json()}
        assert captured["title"] in node_names, (
            f"Huly epic title '{captured['title']}' should match a Feature Node name"
        )


# ===========================================================================
# HulyClient unit tests (no DB needed)
# ===========================================================================


class TestHulyClientUnit:
    """Unit tests for the HulyClient — no database required."""

    def test_push_epic_returns_huly_id_on_success(self):
        """HulyClient.push_epic returns the Huly epic ID."""
        client = HulyClient(base_url="http://localhost:8087")

        # Mock httpx.post to return a successful RPC response
        def mock_post(url, **kwargs):
            req = httpx.Request("POST", url, json=kwargs.get("json"))
            resp = httpx.Response(
                200,
                request=req,
                content=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"id": "huly-epic-abc123"},
                }),
            )
            return resp

        with patch("httpx.post", side_effect=mock_post):
            result = client.push_epic(
                forge_entity_id=uuid4(),
                title="Test Epic",
                description="Test description",
                requirement_id=uuid4(),
            )
        assert result == "huly-epic-abc123"

    def test_push_epic_raises_on_http_error(self):
        """HulyClient.push_epic raises HulyPushError on network failure."""
        client = HulyClient(base_url="http://localhost:8087")

        with patch("httpx.post", side_effect=httpx.ConnectError("Connection refused")):
            with pytest.raises(HulyPushError):
                client.push_epic(
                    forge_entity_id=uuid4(),
                    title="Test",
                    description="Test",
                    requirement_id=uuid4(),
                )

    def test_push_epic_raises_on_rpc_error(self):
        """HulyClient.push_epic raises HulyPushError on RPC error response."""
        client = HulyClient(base_url="http://localhost:8087")

        def mock_post(url, **kwargs):
            req = httpx.Request("POST", url, json=kwargs.get("json"))
            resp = httpx.Response(
                200,
                request=req,
                content=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "error": {"message": "Unauthorized"},
                }),
            )
            return resp

        with patch("httpx.post", side_effect=mock_post):
            with pytest.raises(HulyPushError, match="Unauthorized"):
                client.push_epic(
                    forge_entity_id=uuid4(),
                    title="Test",
                    description="Test",
                    requirement_id=uuid4(),
                )

    def test_no_read_back_methods_exist(self):
        """HulyClient has no read-back methods (one-way mirror enforced)."""
        public_methods = [m for m in dir(HulyClient) if not m.startswith("_")]
        for method in public_methods:
            assert not method.startswith("get"), f"Read-back {method} found"
            assert not method.startswith("list"), f"Read-back {method} found"
            assert not method.startswith("fetch"), f"Read-back {method} found"
            assert not method.startswith("read"), f"Read-back {method} found"
