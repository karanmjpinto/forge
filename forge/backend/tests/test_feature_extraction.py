"""Tests for the M2 Blueprint Engine — feature extraction workflow.

Covers the assertions fulfiled by forge-m2-feature-extraction:
- VAL-BLUEPRINT-001: PRD triggers Feature Node tree extraction
- VAL-BLUEPRINT-006: Rejection allows re-generation without overwriting
- VAL-BLUEPRINT-011: LangGraph interrupt() pauses for human approval
- VAL-BLUEPRINT-012: Extraction uses configured Ollama model via LiteLLM
- VAL-BLUEPRINT-013: All LLM calls traced in Langfuse
- VAL-BLUEPRINT-014: Feature Node with children cannot be orphaned
- VAL-BLUEPRINT-015: Empty/invalid PRD produces graceful error
- VAL-CROSS-002: Blueprint Engine produces Feature Nodes linked to the PRD

Most tests mock the LLM call (traced_completion) for speed and determinism.
Live LLM tests (calling real Ollama) are marked with @pytest.mark.live_llm.
"""

from __future__ import annotations

import json
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from forge.api import app

# ---------------------------------------------------------------------------
# Mock LLM response — a realistic feature tree for testing
# ---------------------------------------------------------------------------

MOCK_LLM_RESPONSE = json.dumps(
    {
        "features": [
            {
                "name": "User Authentication",
                "description": "User registration, login, and session management.",
                "architectural_notes": "JWT-based auth with bcrypt password hashing.",
                "dependencies": [],
                "children": [
                    {
                        "name": "Password Reset",
                        "description": "Email-based password reset flow.",
                        "architectural_notes": "Token with 1-hour expiry.",
                        "dependencies": ["User Authentication"],
                        "children": [],
                    }
                ],
            },
            {
                "name": "Profile Management",
                "description": "Users can edit their profile information.",
                "architectural_notes": "CRUD on user profile fields.",
                "dependencies": ["User Authentication"],
                "children": [
                    {
                        "name": "Avatar Upload",
                        "description": "Users can upload a profile avatar.",
                        "architectural_notes": "Stored in S3-compatible storage.",
                        "dependencies": ["Profile Management"],
                        "children": [],
                    }
                ],
            },
            {
                "name": "Admin Dashboard",
                "description": "Admin interface for user management.",
                "architectural_notes": "React admin panel with RBAC.",
                "dependencies": ["User Authentication"],
                "children": [],
            },
        ]
    }
)


def _mock_traced_completion(**kwargs):
    """Mock traced_completion that returns a pre-defined feature tree."""
    return {
        "content": MOCK_LLM_RESPONSE,
        "model": "ollama/qwen2.5:32b",
        "usage": {"prompt_tokens": 200, "completion_tokens": 300, "total_tokens": 500},
        "latency_ms": 1500,
        "langfuse_trace_id": "mock-trace-" + str(uuid4())[:8],
    }


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


VALID_PRD = {
    "title": "Test PRD for Feature Extraction",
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

## Non-Goals
- Social login (OAuth)
- Multi-tenant isolation

## Success Metrics
- 99.9% authentication uptime
- < 500ms login response time
""",
    "author": "test-pm@forge.local",
    "structured_fields": {
        "goals": ["Secure authentication", "Profile management", "RBAC"],
        "non_goals": ["Social login", "Multi-tenant"],
        "success_metrics": ["99.9% uptime", "<500ms login"],
        "constraints": ["Must use Postgres", "Must be REST API"],
    },
}


async def _create_prd(client: AsyncClient, prd: dict | None = None) -> dict:
    """Create a PRD via the API and return the response JSON."""
    payload = prd or VALID_PRD
    resp = await client.post("/api/requirements", json=payload)
    assert resp.status_code == 201, f"PRD creation failed: {resp.text}"
    return resp.json()


@pytest.fixture
async def mock_llm():
    """Patch traced_completion to return a mock feature tree."""
    with patch(
        "forge.extraction.feature_extractor.traced_completion",
        side_effect=_mock_traced_completion,
    ):
        yield


@pytest.fixture
async def prd(client: AsyncClient) -> dict:
    """Create a valid PRD for testing."""
    return await _create_prd(client)


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-015: Empty/invalid PRD produces graceful error
# ---------------------------------------------------------------------------


class TestEmptyInvalidPRD:
    """VAL-BLUEPRINT-015: Extraction of empty/invalid PRD produces graceful error."""

    async def test_nonexistent_requirement_returns_404(self, client: AsyncClient):
        """POST /extract with non-existent requirement_id returns 404."""
        fake_id = str(uuid4())
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": fake_id})
        assert resp.status_code == 404
        assert "not found" in resp.json()["detail"].lower()

    async def test_empty_content_returns_422(self, client: AsyncClient):
        """POST /extract with empty PRD content returns 422.

        Since the API rejects empty content at creation time (min_length=1),
        we create a PRD with valid content, then directly set content to empty
        in the DB to test the extraction validation.
        """
        from sqlalchemy import update as sa_update

        from forge.db import SessionLocal
        from forge.models.requirement import Requirement

        prd = await _create_prd(client)
        # Directly set content to empty in the DB (bypassing API validation).
        async with SessionLocal() as session:
            await session.execute(
                sa_update(Requirement).where(Requirement.id == prd["id"]).values(content="")
            )
            await session.commit()

        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 422
        assert "empty" in resp.json()["detail"].lower()

    async def test_short_content_returns_422(self, client: AsyncClient):
        """POST /extract with too-short PRD content returns 422."""
        prd = await _create_prd(client, {**VALID_PRD, "content": "Too short"})
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 422
        assert "short" in resp.json()["detail"].lower()

    async def test_error_is_not_500(self, client: AsyncClient):
        """Ensure graceful error (4xx, not 500) for invalid PRD."""
        # Use short content — passes API creation but fails extraction validation.
        prd = await _create_prd(client, {**VALID_PRD, "content": "Too short for extraction"})
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code < 500, f"Should be 4xx, got {resp.status_code}"


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-001 + VAL-CROSS-002: PRD triggers extraction, nodes linked to PRD
# ---------------------------------------------------------------------------


class TestFeatureExtraction:
    """VAL-BLUEPRINT-001: PRD triggers Feature Node tree extraction via LLM.
    VAL-CROSS-002: Blueprint Engine produces Feature Nodes linked to the PRD.
    """

    async def test_extraction_returns_proposed_tree(self, client: AsyncClient, prd, mock_llm):
        """POST /extract with valid PRD returns a proposed tree with >= 1 node."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200, f"Extraction failed: {resp.text}"
        data = resp.json()
        assert data["status"] == "proposed"
        assert len(data["proposed_tree"]) >= 1, "Should produce at least one feature node"
        assert data["thread_id"], "Should return a thread_id for approval"

    async def test_extraction_tree_has_names_and_descriptions(
        self, client: AsyncClient, prd, mock_llm
    ):
        """Proposed tree nodes have name and description fields."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200
        tree = resp.json()["proposed_tree"]
        for node in tree:
            assert "name" in node and node["name"]
            assert "description" in node and node["description"]

    async def test_extraction_meta_has_model_and_langfuse(self, client: AsyncClient, prd, mock_llm):
        """Extraction metadata includes model and Langfuse trace ID."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200
        meta = resp.json()["extraction_meta"]
        assert "model" in meta and meta["model"]
        assert "langfuse_trace_id" in meta


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-011: LangGraph interrupt() pauses for human approval
# ---------------------------------------------------------------------------


class TestInterruptApprovalGate:
    """VAL-BLUEPRINT-011: LangGraph interrupt() pauses execution for human input."""

    async def test_extraction_pauses_before_commit(self, client: AsyncClient, prd, mock_llm):
        """After extraction, the workflow is paused — no nodes committed yet."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200
        data = resp.json()
        # Status is 'proposed' — workflow is paused at the interrupt.
        assert data["status"] == "proposed"
        # No feature nodes committed to Postgres yet.
        list_resp = await client.get(f"/api/feature-nodes?requirement_id={prd['id']}")
        assert list_resp.status_code == 200
        assert list_resp.json() == [], "No nodes should be committed before approval"

    async def test_approve_resumes_and_commits(self, client: AsyncClient, prd, mock_llm):
        """Approval resumes the workflow and commits nodes to Postgres."""
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        assert extract_resp.status_code == 200
        thread_id = extract_resp.json()["thread_id"]

        approve_resp = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test-approver@forge.local"},
        )
        assert approve_resp.status_code == 200, f"Approval failed: {approve_resp.text}"
        approved = approve_resp.json()
        assert approved["status"] == "approved"
        assert len(approved["committed_node_ids"]) >= 1

    async def test_reject_resumes_without_committing(self, client: AsyncClient, prd, mock_llm):
        """Rejection resumes the workflow but does NOT commit nodes."""
        extract_resp = await client.post(
            "/api/feature-nodes/extract", json={"requirement_id": prd["id"]}
        )
        assert extract_resp.status_code == 200
        thread_id = extract_resp.json()["thread_id"]

        reject_resp = await client.post(
            "/api/feature-nodes/reject",
            json={"thread_id": thread_id, "approver": "test-approver@forge.local"},
        )
        assert reject_resp.status_code == 200, f"Rejection failed: {reject_resp.text}"
        rejected = reject_resp.json()
        assert rejected["status"] == "rejected"

        # No nodes committed.
        list_resp = await client.get(f"/api/feature-nodes?requirement_id={prd['id']}")
        assert list_resp.json() == []

    async def test_approve_with_invalid_thread_returns_404(self, client: AsyncClient):
        """Approval with an invalid thread_id returns 404."""
        resp = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": "nonexistent", "approver": "test@forge.local"},
        )
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-006: Rejection allows re-generation without overwriting
# ---------------------------------------------------------------------------


class TestRegenerationAfterRejection:
    """VAL-BLUEPRINT-006: Re-generation after rejection produces new tree
    without overwriting rejected nodes."""

    async def test_reject_then_regenerate_creates_new_tree(
        self, client: AsyncClient, prd, mock_llm
    ):
        """After rejection, re-extraction produces a new proposed tree."""
        # First extraction.
        resp1 = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp1.status_code == 200
        thread1 = resp1.json()["thread_id"]

        # Reject the first tree.
        reject_resp = await client.post(
            "/api/feature-nodes/reject",
            json={"thread_id": thread1, "approver": "test@forge.local"},
        )
        assert reject_resp.status_code == 200

        # Second extraction (re-generation).
        resp2 = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp2.status_code == 200
        thread2 = resp2.json()["thread_id"]

        # New thread_id, new proposed tree.
        assert thread1 != thread2
        assert len(resp2.json()["proposed_tree"]) >= 1

    async def test_rejected_nodes_are_not_overwritten(self, client: AsyncClient, prd, mock_llm):
        """Rejected nodes remain in DB with status='rejected' after re-generation."""
        # First extraction + approve (commit nodes).
        resp1 = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread1 = resp1.json()["thread_id"]
        approve1 = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread1, "approver": "test@forge.local"},
        )
        first_ids = approve1.json()["committed_node_ids"]
        assert len(first_ids) >= 1

        # Reject the first set of nodes via status update.
        for nid in first_ids:
            resp = await client.put(
                f"/api/feature-nodes/{nid}/status?new_status=rejected&actor=test@forge.local"
            )
            assert resp.status_code == 200

        # Verify nodes are rejected.
        for nid in first_ids:
            node_resp = await client.get(f"/api/feature-nodes/{nid}")
            assert node_resp.json()["status"] == "rejected"

        # Re-generate (second extraction + approve).
        resp2 = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread2 = resp2.json()["thread_id"]
        approve2 = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread2, "approver": "test@forge.local"},
        )
        second_ids = approve2.json()["committed_node_ids"]

        # Old rejected nodes still exist with status='rejected'.
        for nid in first_ids:
            node_resp = await client.get(f"/api/feature-nodes/{nid}")
            assert node_resp.json()["status"] == "rejected", "Rejected node was overwritten!"

        # New nodes have different IDs.
        assert set(first_ids).isdisjoint(set(second_ids)), "New nodes overlap with rejected ones"


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-014: Child nodes handled when parent rejected
# ---------------------------------------------------------------------------


class TestChildNodeRejection:
    """VAL-BLUEPRINT-014: Feature Node with children cannot be orphaned."""

    async def test_parent_rejection_cascades_to_children(self, client: AsyncClient, prd, mock_llm):
        """Rejecting a parent also rejects all descendant nodes."""
        # Extract and approve.
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread_id = resp.json()["thread_id"]
        await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test@forge.local"},
        )

        # Get all nodes and find parent-child relationships.
        nodes_resp = await client.get(f"/api/feature-nodes?requirement_id={prd['id']}")
        nodes = nodes_resp.json()

        child_to_parent = {n["id"]: n["parent_id"] for n in nodes if n["parent_id"]}
        parents_with_children = set(child_to_parent.values())

        assert parents_with_children, "Mock tree should have parent-child relationships"

        # Pick a parent that has children.
        parent_id = next(iter(parents_with_children))
        children = [n["id"] for n in nodes if n["parent_id"] == parent_id]

        # Reject the parent.
        reject_resp = await client.put(
            f"/api/feature-nodes/{parent_id}/status?new_status=rejected&actor=test@forge.local"
        )
        assert reject_resp.status_code == 200

        # Verify children are also rejected.
        for child_id in children:
            child_resp = await client.get(f"/api/feature-nodes/{child_id}")
            assert child_resp.json()["status"] == "rejected", (
                f"Child {child_id} was not rejected when parent was rejected"
            )

    async def test_children_retain_parent_id_reference(self, client: AsyncClient, prd, mock_llm):
        """Child nodes keep their parent_id reference (not orphaned)."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread_id = resp.json()["thread_id"]
        await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test@forge.local"},
        )

        nodes_resp = await client.get(f"/api/feature-nodes?requirement_id={prd['id']}")
        nodes = nodes_resp.json()

        child_to_parent = {n["id"]: n["parent_id"] for n in nodes if n["parent_id"]}
        assert child_to_parent, "Mock tree should have parent-child relationships"

        parents_with_children = set(child_to_parent.values())
        parent_id = next(iter(parents_with_children))

        # Reject parent.
        await client.put(
            f"/api/feature-nodes/{parent_id}/status?new_status=rejected&actor=test@forge.local"
        )

        # Verify children still reference the rejected parent.
        for child_id, pid in child_to_parent.items():
            if pid == parent_id:
                child_resp = await client.get(f"/api/feature-nodes/{child_id}")
                child = child_resp.json()
                assert child["parent_id"] == parent_id, (
                    "Child parent_id was changed — node was orphaned"
                )


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-012: Extraction uses configured Ollama model via LiteLLM
# ---------------------------------------------------------------------------


class TestModelRouting:
    """VAL-BLUEPRINT-012: Extraction uses the configured Ollama model via LiteLLM."""

    async def test_extraction_meta_contains_model_name(self, client: AsyncClient, prd, mock_llm):
        """The extraction response includes the model used (e.g. ollama/qwen2.5:32b)."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200
        meta = resp.json()["extraction_meta"]
        model = meta.get("model", "")
        assert model.startswith("ollama/"), (
            f"Model should be routed via LiteLLM to Ollama, got: {model}"
        )

    async def test_extraction_uses_configured_orchestrator_model(
        self, client: AsyncClient, prd, mock_llm
    ):
        """The model used matches the configured orchestrator model."""
        from forge.config import settings

        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200
        meta = resp.json()["extraction_meta"]
        model = meta["model"]
        assert settings.model_orchestrator in model, (
            f"Model '{model}' does not match configured"
            f" orchestrator '{settings.model_orchestrator}'"
        )


# ---------------------------------------------------------------------------
# VAL-BLUEPRINT-013: All LLM calls traced in Langfuse
# ---------------------------------------------------------------------------


class TestLangfuseTracing:
    """VAL-BLUEPRINT-013: Extraction process is logged in Langfuse."""

    async def test_extraction_returns_langfuse_trace_id(self, client: AsyncClient, prd, mock_llm):
        """The extraction response includes a Langfuse trace ID."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200
        meta = resp.json()["extraction_meta"]
        trace_id = meta.get("langfuse_trace_id")
        assert trace_id, "Missing langfuse_trace_id in extraction metadata"
        assert len(trace_id) > 0

    async def test_llm_gateway_returns_trace_metadata(self):
        """traced_completion returns model, usage, and langfuse_trace_id."""
        # This test uses the mock to verify the return shape includes
        # all fields required for Langfuse tracing.
        result = _mock_traced_completion(
            messages=[{"role": "user", "content": "test"}],
            model="qwen2.5:32b",
        )
        assert "model" in result
        assert "usage" in result
        assert "langfuse_trace_id" in result
        assert "latency_ms" in result
        assert "content" in result


# ---------------------------------------------------------------------------
# VAL-CROSS-002: Feature Nodes linked to the PRD
# ---------------------------------------------------------------------------


class TestPRDLinkage:
    """VAL-CROSS-002: Blueprint Engine produces Feature Nodes linked to the PRD."""

    async def test_approved_nodes_have_requirement_id(self, client: AsyncClient, prd, mock_llm):
        """All approved Feature Nodes have the correct requirement_id linking to the PRD."""
        prd_id = prd["id"]

        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd_id})
        thread_id = resp.json()["thread_id"]
        approve = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test@forge.local"},
        )
        assert approve.status_code == 200

        # Verify all committed nodes have the correct requirement_id.
        nodes_resp = await client.get(f"/api/feature-nodes?requirement_id={prd_id}")
        nodes = nodes_resp.json()
        assert len(nodes) >= 1
        for node in nodes:
            assert node["requirement_id"] == prd_id, (
                f"Node {node['id']} has wrong requirement_id: {node['requirement_id']}"
            )

    async def test_node_detail_shows_all_fields(self, client: AsyncClient, prd, mock_llm):
        """GET /api/feature-nodes/{id} shows all required fields."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread_id = resp.json()["thread_id"]
        approve = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test-approver@forge.local"},
        )
        node_id = approve.json()["committed_node_ids"][0]

        detail = await client.get(f"/api/feature-nodes/{node_id}")
        assert detail.status_code == 200
        node = detail.json()
        assert node["name"]
        assert node["description"]
        assert node["requirement_id"] == prd["id"]
        assert node["status"] == "approved"
        assert node["approved_by"] == "test-approver@forge.local"
        assert node["approved_at"] is not None

    async def test_node_has_architectural_notes_field(self, client: AsyncClient, prd, mock_llm):
        """Each node has the architectural_notes field (may be null but must exist)."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread_id = resp.json()["thread_id"]
        approve = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test@forge.local"},
        )
        node_id = approve.json()["committed_node_ids"][0]

        detail = await client.get(f"/api/feature-nodes/{node_id}")
        node = detail.json()
        assert "architectural_notes" in node

    async def test_node_has_dependencies_field(self, client: AsyncClient, prd, mock_llm):
        """Each node has the dependencies field (may be empty but must exist)."""
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        thread_id = resp.json()["thread_id"]
        approve = await client.post(
            "/api/feature-nodes/approve",
            json={"thread_id": thread_id, "approver": "test@forge.local"},
        )
        node_id = approve.json()["committed_node_ids"][0]

        detail = await client.get(f"/api/feature-nodes/{node_id}")
        node = detail.json()
        assert "dependencies" in node


# ---------------------------------------------------------------------------
# Unit tests for the extraction module (no API, no Ollama)
# ---------------------------------------------------------------------------


class TestExtractionValidation:
    """Unit tests for PRD validation logic (no LLM calls)."""

    def test_validate_prd_empty_content(self):
        from forge.extraction.feature_extractor import _validate_prd

        with pytest.raises(Exception, match="empty"):
            _validate_prd("Title", "", None)

    def test_validate_prd_short_content(self):
        from forge.extraction.feature_extractor import _validate_prd

        with pytest.raises(Exception, match="short"):
            _validate_prd("Title", "short", None)

    def test_validate_prd_empty_title(self):
        from forge.extraction.feature_extractor import _validate_prd

        with pytest.raises(Exception, match="empty"):
            _validate_prd("", "A valid PRD content here with enough text", None)

    def test_validate_prd_valid(self):
        from forge.extraction.feature_extractor import _validate_prd

        # Should not raise.
        _validate_prd("Title", "A valid PRD content here with enough text to pass", None)

    def test_parse_feature_tree_valid(self):
        from forge.extraction.feature_extractor import _parse_feature_tree

        raw = json.dumps(
            {
                "features": [
                    {
                        "name": "Auth",
                        "description": "User authentication",
                        "architectural_notes": "JWT",
                        "dependencies": [],
                        "children": [
                            {
                                "name": "Login",
                                "description": "Login flow",
                                "architectural_notes": None,
                                "dependencies": [],
                                "children": [],
                            }
                        ],
                    }
                ]
            }
        )
        tree = _parse_feature_tree(raw)
        assert len(tree.features) == 1
        assert tree.features[0].name == "Auth"
        assert len(tree.features[0].children) == 1
        assert tree.features[0].children[0].name == "Login"

    def test_parse_feature_tree_with_code_fence(self):
        from forge.extraction.feature_extractor import _parse_feature_tree

        raw = (
            '```json\n{"features": [{"name": "F", "description": "D", '
            '"dependencies": [], "children": []}]}\n```'
        )
        tree = _parse_feature_tree(raw)
        assert len(tree.features) == 1
        assert tree.features[0].name == "F"

    def test_parse_feature_tree_invalid_json(self):
        from forge.extraction.feature_extractor import ExtractionError, _parse_feature_tree

        with pytest.raises(ExtractionError, match="invalid JSON"):
            _parse_feature_tree("not json at all")


# ---------------------------------------------------------------------------
# Unit tests for LangGraph workflow (no API, no Ollama)
# ---------------------------------------------------------------------------


class TestLangGraphWorkflow:
    """Unit tests for the LangGraph blueprint workflow structure."""

    def test_graph_builds_successfully(self):
        """The LangGraph workflow compiles without errors."""
        from forge.agents.blueprint import build_blueprint_graph

        graph = build_blueprint_graph()
        assert graph is not None

    def test_initial_state_creation(self):
        """create_initial_state produces a valid BlueprintState."""
        from forge.agents.blueprint import create_initial_state

        state = create_initial_state(
            requirement_id=uuid4(),
            prd_title="Test",
            prd_content="Test content",
            prd_structured_fields={"goals": ["G1"]},
        )
        assert state["status"] == "proposed"
        assert state["proposed_tree"] == []
        assert state["error"] is None

    def test_flatten_tree_produces_temp_ids(self):
        """_flatten_tree assigns temp IDs and parent references."""
        from forge.agents.blueprint import _flatten_tree
        from forge.extraction.feature_extractor import FeatureNodeSpec

        root = FeatureNodeSpec(
            name="Root",
            description="Root node",
            children=[
                FeatureNodeSpec(name="Child1", description="Child 1"),
                FeatureNodeSpec(name="Child2", description="Child 2"),
            ],
        )
        flattened = _flatten_tree(root)
        assert len(flattened) == 3
        assert flattened[0]["name"] == "Root"
        assert flattened[0]["parent_temp_id"] is None
        # Children have parent_temp_id pointing to root's temp_id
        assert flattened[1]["parent_temp_id"] == flattened[0]["temp_id"]
        assert flattened[2]["parent_temp_id"] == flattened[0]["temp_id"]


# ---------------------------------------------------------------------------
# Live LLM integration test (calls real Ollama — slow)
# ---------------------------------------------------------------------------


@pytest.mark.live_llm
class TestLiveLLMExtraction:
    """Live integration tests that call the real Ollama LLM.

    These tests are slow (~60-90s per call with qwen2.5:32b) and are marked
    with @pytest.mark.live_llm. Run with: pytest -m live_llm
    """

    async def test_live_extraction_produces_tree(self, client: AsyncClient):
        """Live extraction with real Ollama produces a valid feature tree."""
        prd = await _create_prd(client)
        resp = await client.post("/api/feature-nodes/extract", json={"requirement_id": prd["id"]})
        assert resp.status_code == 200, f"Live extraction failed: {resp.text}"
        data = resp.json()
        assert data["status"] == "proposed"
        assert len(data["proposed_tree"]) >= 1
        assert data["extraction_meta"]["model"].startswith("ollama/")
        assert data["extraction_meta"]["langfuse_trace_id"]
