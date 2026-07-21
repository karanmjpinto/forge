"""Feature Node API — Blueprint Engine endpoints (M2).

Endpoints:
- POST   /api/feature-nodes/extract       — trigger LLM extraction from a PRD
- POST   /api/feature-nodes/approve        — approve a proposed tree (resumes LangGraph)
- POST   /api/feature-nodes/reject         — reject a proposed tree (allows re-generation)
- GET    /api/feature-nodes                 — list nodes (filter by req_id, status)
- GET    /api/feature-nodes/{id}            — retrieve a single feature node
- PUT    /api/feature-nodes/{id}/status     — update a feature node's status

The extraction workflow uses LangGraph with interrupt() for human-in-the-loop
approval (VAL-BLUEPRINT-011). LLM calls route through LiteLLM to Ollama
(VAL-BLUEPRINT-012) and are traced in Langfuse (VAL-BLUEPRINT-013).

Re-generation after rejection produces new nodes without overwriting rejected
ones (VAL-BLUEPRINT-006). Child nodes are handled consistently when a parent
is rejected (VAL-BLUEPRINT-014). Empty/invalid PRDs produce graceful 4xx
errors (VAL-BLUEPRINT-015).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.blueprint import build_blueprint_graph, create_initial_state
from forge.audit import (
    ACTION_APPROVED,
    ACTION_EXTRACTED,
    ACTION_REJECTED,
    ACTION_UPDATED,
    ENTITY_FEATURE_NODE,
    log_event,
)
from forge.db import get_session
from forge.huly import sync_feature_node
from forge.models.feature_node import FeatureNode
from forge.models.requirement import Requirement

from .feature_schemas import (
    ApprovalRequest,
    ApprovalResponse,
    ExtractRequest,
    ExtractResponse,
    FeatureNodeListItem,
    FeatureNodeOut,
    FeatureNodeUpdate,
)

router = APIRouter(prefix="/api/feature-nodes", tags=["feature-nodes"])

# ---------------------------------------------------------------------------
# In-memory store for LangGraph workflow states (thread_id -> compiled graph).
# In production this would use a Postgres checkpointer; for M2 the
# MemorySaver is sufficient since extraction is a synchronous request-response
# cycle with an interrupt for human approval.
# ---------------------------------------------------------------------------
_workflow_store: dict[str, Any] = {}


async def _get_requirement_or_404(session: AsyncSession, requirement_id: UUID) -> Requirement:
    req = await session.get(Requirement, requirement_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"requirement {requirement_id} not found",
        )
    return req


def _validate_prd_content(req: Requirement) -> None:
    """Validate PRD has sufficient content for extraction (VAL-BLUEPRINT-015)."""
    if not req.content or not req.content.strip():
        raise HTTPException(
            status_code=422,
            detail="PRD content is empty — cannot extract features",
        )
    if len(req.content.strip()) < 20:
        raise HTTPException(
            status_code=422,
            detail=f"PRD content is too short ({len(req.content.strip())} chars) — "
            "need at least 20 characters for meaningful extraction",
        )


# ---------------------------------------------------------------------------
# POST /api/feature-nodes/extract
# ---------------------------------------------------------------------------


@router.post(
    "/extract",
    response_model=ExtractResponse,
    status_code=status.HTTP_200_OK,
    summary="Extract a Feature Node tree from an approved PRD via LLM",
)
async def extract_feature_nodes(
    payload: ExtractRequest,
    session: AsyncSession = Depends(get_session),
) -> ExtractResponse:
    """Trigger LLM-based Feature Node tree extraction from a PRD.

    The extraction uses LlamaIndex + LiteLLM routing to the configured Ollama
    model (VAL-BLUEPRINT-012). All LLM calls are traced in Langfuse
    (VAL-BLUEPRINT-013). The workflow pauses at a LangGraph interrupt() for
    human approval (VAL-BLUEPRINT-011).

    Returns a ``thread_id`` that is used to approve or reject the proposed
    tree via the /approve or /reject endpoints.

    Empty/invalid PRDs return 422 (VAL-BLUEPRINT-015).
    Re-generation after rejection creates new nodes without overwriting
    rejected ones (VAL-BLUEPRINT-006).
    """
    req = await _get_requirement_or_404(session, payload.requirement_id)
    _validate_prd_content(req)

    # Build the LangGraph workflow and run it up to the interrupt.
    graph = build_blueprint_graph()
    thread_id = str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_id}}

    initial_state = create_initial_state(
        requirement_id=req.id,
        prd_title=req.title,
        prd_content=req.content,
        prd_structured_fields=req.structured_fields,
    )

    try:
        result = graph.invoke(initial_state, config=config)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM extraction failed: {exc}",
        ) from exc

    # Store the graph instance for resuming after approval/rejection.
    _workflow_store[thread_id] = {
        "graph": graph,
        "config": config,
        "requirement_id": str(req.id),
        "proposed_tree": result.get("proposed_tree", []),
    }

    if result.get("status") == "error":
        # Extraction error (empty PRD caught by LLM, parse error, etc.)
        raise HTTPException(
            status_code=422,
            detail=result.get("error", "Feature extraction failed"),
        )

    # Log the extraction audit event.
    await log_event(
        session,
        entity_type=ENTITY_FEATURE_NODE,
        entity_id=req.id,  # use requirement ID as the entity for the extraction event
        action=ACTION_EXTRACTED,
        actor="system",
        metadata={
            "requirement_id": str(req.id),
            "thread_id": thread_id,
            "node_count": len(result.get("proposed_tree", [])),
            "model": result.get("extraction_meta", {}).get("model"),
            "langfuse_trace_id": result.get("extraction_meta", {}).get("langfuse_trace_id"),
        },
    )
    await session.commit()

    return ExtractResponse(
        thread_id=thread_id,
        status=result.get("status", "proposed"),
        proposed_tree=result.get("proposed_tree", []),
        extraction_meta=result.get("extraction_meta", {}),
        error=result.get("error"),
    )


# ---------------------------------------------------------------------------
# POST /api/feature-nodes/approve
# ---------------------------------------------------------------------------


@router.post(
    "/approve",
    response_model=ApprovalResponse,
    status_code=status.HTTP_200_OK,
    summary="Approve a proposed Feature Node tree (commits to Postgres)",
)
async def approve_feature_nodes(
    payload: ApprovalRequest,
    session: AsyncSession = Depends(get_session),
) -> ApprovalResponse:
    """Approve the proposed Feature Node tree for a given thread.

    Resumes the LangGraph workflow from the interrupt() with decision='approved'.
    The proposed nodes are persisted to the ``feature_nodes`` table with
    status='approved', approved_by, and approved_at populated
    (VAL-BLUEPRINT-005, VAL-BLUEPRINT-016).

    Parent-child relationships are resolved from temp IDs to real UUIDs.
    """
    wf = _workflow_store.get(payload.thread_id)
    if wf is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"thread {payload.thread_id} not found — extraction may have expired",
        )

    graph = wf["graph"]
    config = wf["config"]
    proposed_tree: list[dict[str, Any]] = wf["proposed_tree"]
    requirement_id = UUID(wf["requirement_id"])

    # Resume the workflow with 'approved'.
    from langgraph.types import Command

    graph.invoke(Command(resume="approved"), config=config)

    # Persist the proposed nodes to Postgres with status='approved'.
    temp_to_uuid: dict[str, UUID] = {}
    committed_ids: list[UUID] = []

    for node_spec in proposed_tree:
        temp_id = node_spec["temp_id"]
        parent_temp_id = node_spec.get("parent_temp_id")
        parent_id = temp_to_uuid.get(parent_temp_id) if parent_temp_id else None

        node = FeatureNode(
            requirement_id=requirement_id,
            parent_id=parent_id,
            name=node_spec["name"],
            description=node_spec["description"],
            architectural_notes=node_spec.get("architectural_notes"),
            dependencies=[],  # dependencies resolved later by name -> UUID
            status="approved",
            approved_by=payload.approver,
            approved_at=datetime.now(UTC),
        )
        session.add(node)
        await session.flush()
        temp_to_uuid[temp_id] = node.id
        committed_ids.append(node.id)

    # Resolve dependencies by name (best-effort: match names within this tree).
    # This is a second pass now that all UUIDs are known.
    name_to_uuid = {}
    for node_spec in proposed_tree:
        temp_id = node_spec["temp_id"]
        if temp_id in temp_to_uuid:
            name_to_uuid[node_spec["name"]] = temp_to_uuid[temp_id]

    for node_spec in proposed_tree:
        temp_id = node_spec["temp_id"]
        if temp_id not in temp_to_uuid:
            continue
        deps = node_spec.get("dependencies", [])
        resolved_deps = [
            name_to_uuid[dep]
            for dep in deps
            if dep in name_to_uuid and name_to_uuid[dep] != temp_to_uuid[temp_id]
        ]
        if resolved_deps:
            await session.execute(
                update(FeatureNode)
                .where(FeatureNode.id == temp_to_uuid[temp_id])
                .values(dependencies=resolved_deps)
            )

    # Log audit events for each approved node.
    for node_id in committed_ids:
        await log_event(
            session,
            entity_type=ENTITY_FEATURE_NODE,
            entity_id=node_id,
            action=ACTION_APPROVED,
            actor=payload.approver,
            metadata={"thread_id": payload.thread_id, "requirement_id": str(requirement_id)},
        )

    # One-way mirror sync: push approved nodes to Huly (if enabled) or the
    # fallback task_tracking table (VAL-BLUEPRINT-008, VAL-BLUEPRINT-019,
    # VAL-CROSS-028). Sync failures are logged but do NOT block approval
    # or roll back the transaction (VAL-BLUEPRINT-018).
    sync_results: list[dict[str, str | bool]] = []
    for node_id in committed_ids:
        node = await session.get(FeatureNode, node_id)
        if node is not None:
            sync_res = await sync_feature_node(session, node, actor=payload.approver)
            sync_results.append(sync_res)

    await session.commit()

    # Clean up the workflow store.
    _workflow_store.pop(payload.thread_id, None)

    return ApprovalResponse(
        status="approved",
        thread_id=payload.thread_id,
        committed_node_ids=committed_ids,
        sync_results=sync_results,
    )


# ---------------------------------------------------------------------------
# POST /api/feature-nodes/reject
# ---------------------------------------------------------------------------


@router.post(
    "/reject",
    response_model=ApprovalResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject a proposed Feature Node tree (allows re-generation)",
)
async def reject_feature_nodes(
    payload: ApprovalRequest,
    session: AsyncSession = Depends(get_session),
) -> ApprovalResponse:
    """Reject the proposed Feature Node tree for a given thread.

    Resumes the LangGraph workflow from the interrupt() with decision='rejected'.
    No nodes are persisted (the proposed tree was never committed). The
    rejection is recorded as an audit event.

    Re-generation is available by calling /extract again with the same
    requirement_id. The new extraction produces new nodes without
    overwriting any previously rejected nodes (VAL-BLUEPRINT-006).
    """
    wf = _workflow_store.get(payload.thread_id)
    if wf is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"thread {payload.thread_id} not found — extraction may have expired",
        )

    graph = wf["graph"]
    config = wf["config"]
    requirement_id = UUID(wf["requirement_id"])

    # Resume the workflow with 'rejected'.
    from langgraph.types import Command

    graph.invoke(Command(resume="rejected"), config=config)

    # Log the rejection audit event (against the requirement, since no
    # feature nodes were persisted).
    await log_event(
        session,
        entity_type=ENTITY_FEATURE_NODE,
        entity_id=requirement_id,
        action=ACTION_REJECTED,
        actor=payload.approver,
        metadata={
            "thread_id": payload.thread_id,
            "requirement_id": str(requirement_id),
            "proposed_node_count": len(wf["proposed_tree"]),
        },
    )
    await session.commit()

    # Clean up the workflow store.
    _workflow_store.pop(payload.thread_id, None)

    return ApprovalResponse(
        status="rejected",
        thread_id=payload.thread_id,
        rejected_node_ids=[],
    )


# ---------------------------------------------------------------------------
# GET /api/feature-nodes  (list, filterable)
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[FeatureNodeListItem],
    summary="List Feature Nodes (filterable by requirement_id and status)",
)
async def list_feature_nodes(
    requirement_id: UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[FeatureNode]:
    stmt = select(FeatureNode).order_by(FeatureNode.created_at.desc())
    if requirement_id is not None:
        stmt = stmt.where(FeatureNode.requirement_id == requirement_id)
    if status_filter is not None:
        stmt = stmt.where(FeatureNode.status == status_filter)
    result = await session.execute(stmt)
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# GET /api/feature-nodes/{id}
# ---------------------------------------------------------------------------


@router.get(
    "/{node_id}",
    response_model=FeatureNodeOut,
    summary="Retrieve a single Feature Node",
)
async def get_feature_node(
    node_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> FeatureNode:
    node = await session.get(FeatureNode, node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature_node {node_id} not found",
        )
    return node


# ---------------------------------------------------------------------------
# PUT /api/feature-nodes/{id}/status  (reject a node + cascade to children)
# ---------------------------------------------------------------------------


@router.put(
    "/{node_id}/status",
    response_model=FeatureNodeOut,
    summary="Update a Feature Node's status (cascade rejection to children)",
)
async def update_feature_node_status(
    node_id: UUID,
    new_status: str = Query(
        ...,
        description="New status: proposed, approved, in_progress, done, rejected",
    ),
    actor: str = Query(default="system"),
    session: AsyncSession = Depends(get_session),
) -> FeatureNode:
    """Update a Feature Node's status.

    When a parent is rejected, all descendant nodes are also marked rejected
    (VAL-BLUEPRINT-014). The parent_id references are preserved — child nodes
    are never orphaned.
    """
    valid_statuses = {"proposed", "approved", "in_progress", "done", "rejected"}
    if new_status not in valid_statuses:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of {sorted(valid_statuses)}, got '{new_status}'",
        )

    node = await session.get(FeatureNode, node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature_node {node_id} not found",
        )

    old_status = node.status
    node.status = new_status
    await session.execute(
        update(FeatureNode).where(FeatureNode.id == node_id).values(status=new_status)
    )

    # Cascade rejection to all descendants (VAL-BLUEPRINT-014).
    if new_status == "rejected":
        await _cascade_reject(session, node_id)

    # Log audit event.
    await log_event(
        session,
        entity_type=ENTITY_FEATURE_NODE,
        entity_id=node_id,
        action=ACTION_REJECTED if new_status == "rejected" else ACTION_APPROVED,
        actor=actor,
        metadata={
            "old_status": old_status,
            "new_status": new_status,
            "requirement_id": str(node.requirement_id),
        },
    )
    await session.commit()
    await session.refresh(node)
    return node


async def _cascade_reject(session: AsyncSession, parent_id: UUID) -> list[UUID]:
    """Recursively mark all descendant Feature Nodes as rejected.

    Returns the list of descendant node IDs that were rejected.
    Parent_id references are preserved (children are NOT orphaned).
    """
    rejected: list[UUID] = []
    # BFS through descendants.
    queue: list[UUID] = [parent_id]
    while queue:
        current = queue.pop(0)
        result = await session.execute(
            select(FeatureNode.id).where(FeatureNode.parent_id == current)
        )
        child_ids = [row[0] for row in result.all()]
        for child_id in child_ids:
            await session.execute(
                update(FeatureNode).where(FeatureNode.id == child_id).values(status="rejected")
            )
            rejected.append(child_id)
            queue.append(child_id)
    return rejected


# ---------------------------------------------------------------------------
# PATCH /api/feature-nodes/{id}  (partial update — M7 collaboration)
# ---------------------------------------------------------------------------
@router.patch(
    "/{node_id}",
    response_model=FeatureNodeOut,
    summary="Partially update a Feature Node (name, description, architectural_notes)",
)
async def patch_feature_node(
    node_id: UUID,
    payload: FeatureNodeUpdate,
    session: AsyncSession = Depends(get_session),
) -> FeatureNode:
    """Partially update editable fields on a Feature Node.

    Used by the M7 collaborative architectural-notes editor to persist
    Yjs-edited content back to the canonical Forge Postgres record.
    Only provided (non-None) fields are updated. An audit event is
    logged with the changed fields.
    """
    node = await session.get(FeatureNode, node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature_node {node_id} not found",
        )
    changed: dict[str, Any] = {}
    for field in ("name", "description", "architectural_notes"):
        val = getattr(payload, field)
        if val is not None:
            changed[field] = val
    if changed:
        await session.execute(
            update(FeatureNode).where(FeatureNode.id == node_id).values(**changed)
        )
        await log_event(
            session,
            entity_type=ENTITY_FEATURE_NODE,
            entity_id=node_id,
            action=ACTION_UPDATED,
            actor=payload.actor,
            metadata={"changed_fields": list(changed.keys())},
        )
    await session.commit()
    await session.refresh(node)
    return node
