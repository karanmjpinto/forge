"""Work Order API — CRUD, generation, status transitions, filtering (M3).

Endpoints:
- POST   /api/work-orders/generate          — generate a Work Order from an approved Feature Node
- GET    /api/work-orders                    — list Work Orders (filter by feature_node_id, status)
- GET    /api/work-orders/{id}               — retrieve a single Work Order
- PATCH  /api/work-orders/{id}/status        — transition Work Order status (validated)

Work Order generation (VAL-WORKORDER-003/004/013/014/015/017):
- Reads an approved Feature Node + codebase index.
- Uses pgvector semantic search to identify top-3 relevant files
  (VAL-WORKORDER-004). For greenfield (no index), files_to_touch is empty
  (VAL-WORKORDER-017).
- LLM calls route through LiteLLM to Ollama (VAL-WORKORDER-014) and are
  traced in Langfuse (VAL-WORKORDER-013).
- Creates an audit event for Work Order creation (VAL-WORKORDER-015).
- Generation only from approved Feature Nodes (VAL-CROSS-004).

Status transitions (VAL-WORKORDER-021): pending → approved → assigned →
in_progress → review → done (or → failed). Invalid transitions return 422.

Each Work Order links to its parent Feature Node and transitively to the
parent Requirement/PRD (VAL-WORKORDER-007).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.execution import execute_work_order
from forge.agents.workorder_generator import generate_work_order
from forge.audit import (
    ACTION_CREATED,
    ENTITY_WORK_ORDER,
    log_event,
)
from forge.db import get_session
from forge.huly import sync_work_order
from forge.models.feature_node import FeatureNode
from forge.models.requirement import Requirement
from forge.models.work_order import WorkOrder

from .agent_run_schemas import ExecuteRequest, ExecuteResponse
from .work_order_schemas import (
    APPROVED_STATUSES,
    VALID_TRANSITIONS,
    VALID_WORK_ORDER_STATUSES,
    ApproveRequest,
    GenerateRequest,
    GenerateResponse,
    StatusUpdateRequest,
    WorkOrderListItem,
    WorkOrderOut,
)

router = APIRouter(prefix="/api/work-orders", tags=["work-orders"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_feature_node_or_404(
    session: AsyncSession, node_id: UUID
) -> FeatureNode:
    node = await session.get(FeatureNode, node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature_node {node_id} not found",
        )
    return node


async def _get_work_order_or_404(
    session: AsyncSession, wo_id: UUID
) -> WorkOrder:
    wo = await session.get(WorkOrder, wo_id)
    if wo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"work_order {wo_id} not found",
        )
    return wo


async def _get_approval_gate(session: AsyncSession, branch: str):
    """Look up the approval gate config for a branch (VAL-GOV-007).

    Returns the ApprovalGate row or None if no gate is configured for
    the branch (which means execution is allowed without sign-off).
    """
    from forge.models.approval_gate import ApprovalGate

    result = await session.execute(
        select(ApprovalGate).where(ApprovalGate.branch == branch)
    )
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# POST /api/work-orders/generate
# ---------------------------------------------------------------------------


@router.post(
    "/generate",
    response_model=GenerateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a Work Order from an approved Feature Node",
)
async def generate_work_order_endpoint(
    payload: GenerateRequest,
    session: AsyncSession = Depends(get_session),
) -> GenerateResponse:
    """Generate a Work Order from an approved Feature Node.

    The Feature Node must have ``status='approved'`` (VAL-CROSS-004).
    Generation uses pgvector semantic search to identify the top-3 relevant
    files (VAL-WORKORDER-004) and LLM (via LiteLLM + Ollama) to synthesize
    the implementation plan and acceptance criteria (VAL-WORKORDER-003).

    LLM calls are traced in Langfuse (VAL-WORKORDER-013, VAL-WORKORDER-014).
    An audit event is created for the Work Order (VAL-WORKORDER-015).

    For greenfield projects (no indexed codebase), ``files_to_touch`` is
    empty and the plan is still generated (VAL-WORKORDER-017).
    """
    node = await _get_feature_node_or_404(session, payload.feature_node_id)

    # VAL-CROSS-004: only approved Feature Nodes can generate Work Orders.
    if node.status != "approved":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Feature Node {payload.feature_node_id} has status "
                f"'{node.status}', but Work Order generation requires "
                "status='approved'."
            ),
        )

    # Fetch the parent Requirement (PRD) for additional context.
    req = await session.get(Requirement, node.requirement_id)
    requirement_title = req.title if req else None
    requirement_content = req.content if req else None

    # Generate the Work Order.
    result = await generate_work_order(
        session,
        node,
        requirement_title=requirement_title,
        requirement_content=requirement_content,
        repo_path=payload.repo_path,
        actor=payload.actor,
    )

    # Persist the Work Order.
    wo = WorkOrder(
        feature_node_id=node.id,
        title=result["title"],
        implementation_plan=result["implementation_plan"],
        acceptance_criteria=result["acceptance_criteria"],
        files_to_touch=result["files_to_touch"],
        status="pending",
    )
    session.add(wo)
    await session.flush()

    # Audit event for creation (VAL-WORKORDER-015).
    await log_event(
        session,
        entity_type=ENTITY_WORK_ORDER,
        entity_id=wo.id,
        action=ACTION_CREATED,
        actor=payload.actor,
        metadata={
            "feature_node_id": str(node.id),
            "requirement_id": str(node.requirement_id),
            "title": wo.title,
            "files_to_touch": wo.files_to_touch or [],
            "generation_meta": result["generation_meta"],
        },
    )

    # One-way mirror sync: push the Work Order to Huly as a task (linked
    # to the parent Feature Node's epic) or the fallback task_tracking
    # table (VAL-WORKORDER-008, VAL-CROSS-029, VAL-CROSS-032).
    # CRITICAL: sync failure does NOT block Work Order creation or roll
    # back the transaction (VAL-WORKORDER-018). The sync_work_order
    # function never raises — failures are logged as audit events.
    sync_result = await sync_work_order(session, wo, actor=payload.actor)

    await session.commit()
    await session.refresh(wo)

    return GenerateResponse(
        work_order=WorkOrderOut.model_validate(wo),
        generation_meta=result["generation_meta"],
        sync_result=sync_result,
    )


# ---------------------------------------------------------------------------
# GET /api/work-orders  (list, filterable)
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[WorkOrderListItem],
    summary="List Work Orders (filterable by feature_node_id and status)",
)
async def list_work_orders(
    feature_node_id: UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[WorkOrder]:
    """List all Work Orders, optionally filtered by ``feature_node_id``
    (VAL-WORKORDER-005) or ``status`` (VAL-WORKORDER-022)."""
    stmt = select(WorkOrder).order_by(WorkOrder.created_at.desc())
    if feature_node_id is not None:
        stmt = stmt.where(WorkOrder.feature_node_id == feature_node_id)
    if status_filter is not None:
        stmt = stmt.where(WorkOrder.status == status_filter)
    result = await session.execute(stmt)
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# GET /api/work-orders/{id}
# ---------------------------------------------------------------------------


@router.get(
    "/{wo_id}",
    response_model=WorkOrderOut,
    summary="Retrieve a single Work Order with full details",
)
async def get_work_order(
    wo_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> WorkOrder:
    """Return the full Work Order detail including ``implementation_plan``,
    ``files_to_touch``, ``acceptance_criteria``, ``feature_node_id``, and
    ``status`` (VAL-WORKORDER-006)."""
    return await _get_work_order_or_404(session, wo_id)


# ---------------------------------------------------------------------------
# PATCH /api/work-orders/{id}/status
# ---------------------------------------------------------------------------


@router.patch(
    "/{wo_id}/status",
    response_model=WorkOrderOut,
    summary="Transition a Work Order's status (validated state machine)",
)
async def update_work_order_status(
    wo_id: UUID,
    payload: StatusUpdateRequest,
    session: AsyncSession = Depends(get_session),
) -> WorkOrder:
    """Transition a Work Order's status.

    Valid transitions (VAL-WORKORDER-021):
        pending → approved → assigned → in_progress → review → done
        Any non-terminal → failed

    Invalid transitions (e.g. pending → done) return 422.
    """
    wo = await _get_work_order_or_404(session, wo_id)

    new_status = payload.status
    if new_status not in VALID_WORK_ORDER_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"status must be one of {sorted(VALID_WORK_ORDER_STATUSES)}, "
                f"got '{new_status}'"
            ),
        )

    old_status = wo.status
    allowed = VALID_TRANSITIONS.get(old_status, frozenset())
    if new_status not in allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Invalid status transition: '{old_status}' → '{new_status}'. "
                f"Valid transitions from '{old_status}': {sorted(allowed) or 'none (terminal)'}"
            ),
        )

    wo.status = new_status
    await session.flush()

    # Audit event for the status transition.
    await log_event(
        session,
        entity_type=ENTITY_WORK_ORDER,
        entity_id=wo.id,
        action="status_changed",
        actor=payload.actor,
        metadata={
            "old_status": old_status,
            "new_status": new_status,
            "feature_node_id": str(wo.feature_node_id),
        },
    )
    await session.commit()
    await session.refresh(wo)
    return wo


# ---------------------------------------------------------------------------
# POST /api/work-orders/{id}/approve  (M6 — VAL-GOV-007)
# ---------------------------------------------------------------------------


@router.post(
    "/{wo_id}/approve",
    response_model=WorkOrderOut,
    summary="Human sign-off on a Work Order for a protected branch (VAL-GOV-007)",
)
async def approve_work_order(
    wo_id: UUID,
    payload: ApproveRequest,
    session: AsyncSession = Depends(get_session),
) -> WorkOrder:
    """Record human sign-off on a Work Order for a protected branch.

    This is the approval gate action (VAL-GOV-007). When an approval gate
    is enabled for ``payload.branch`` with ``require_sign_off=True``, the
    execute endpoint blocks until this endpoint is called by a human.

    The endpoint transitions the Work Order from ``pending`` to
    ``approved`` (a valid state-machine transition) and records an audit
    event with ``action='gate_approved'`` and the human actor's email.
    """
    wo = await _get_work_order_or_404(session, wo_id)

    # Transition pending → approved (valid per VALID_TRANSITIONS).
    old_status = wo.status
    if wo.status == "pending":
        wo.status = "approved"
        await session.flush()
    # If the Work Order is already approved/assigned/in_progress/review,
    # we still record the gate approval audit event (idempotent sign-off).

    await log_event(
        session,
        entity_type=ENTITY_WORK_ORDER,
        entity_id=wo.id,
        action="gate_approved",
        actor=payload.actor,
        metadata={
            "branch": payload.branch,
            "old_status": old_status,
            "new_status": wo.status,
            "feature_node_id": str(wo.feature_node_id),
            "comment": payload.comment,
        },
    )
    await session.commit()
    await session.refresh(wo)
    return wo


# ---------------------------------------------------------------------------
# POST /api/work-orders/{id}/execute
# ---------------------------------------------------------------------------


@router.post(
    "/{wo_id}/execute",
    response_model=ExecuteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Execute a Work Order with Gitleaks pre-flight (M4)",
)
async def execute_work_order_endpoint(
    wo_id: UUID,
    payload: ExecuteRequest,
    session: AsyncSession = Depends(get_session),
) -> ExecuteResponse:
    """Trigger execution of a Work Order.

    Approval gate (VAL-GOV-007): if an approval gate is enabled for the
    target branch with ``require_sign_off=True`` and the Work Order has
    not been approved (status is still ``pending``), execution is blocked
    with HTTP 403 and a message requiring human sign-off via
    ``POST /api/work-orders/{id}/approve``.

    The first step of actual execution is always a Gitleaks pre-flight
    secrets scan on the target repo (NFR4 / VAL-EXEC-002). If secrets
    are detected:

    - ``agent_runs.status`` is set to ``blocked``
    - ``agent_runs.gitleaks_status`` is set to ``fail``
    - A security Work Order is created (VAL-EXEC-003 / VAL-CROSS-015)
    - An audit event with ``action='blocked'`` is recorded
    - No OpenHands sandbox is spawned (VAL-CROSS-014)

    If the scan passes, ``gitleaks_status='pass'`` and the run proceeds
    to the orchestrator node (VAL-CROSS-017).
    """
    wo = await _get_work_order_or_404(session, wo_id)

    # --- Approval gate enforcement (VAL-GOV-007) ---
    # Determine the target branch. We infer it from the repo_path's
    # current git branch if possible; default to "main" (the seeded gate).
    branch = "main"
    gate = await _get_approval_gate(session, branch)
    if gate is not None and gate.enabled and gate.require_sign_off:
        if wo.status not in APPROVED_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Work Order {wo_id} requires human sign-off before "
                    f"execution against branch '{branch}'. The approval "
                    f"gate is enabled. Call "
                    f"POST /api/work-orders/{wo_id}/approve with a human "
                    f"actor to record sign-off, then retry execution."
                ),
            )

    result = await execute_work_order(
        session,
        wo,
        repo_path=payload.repo_path,
        actor=payload.actor,
    )

    from .agent_run_schemas import AgentRunOut

    return ExecuteResponse(
        agent_run=AgentRunOut.model_validate(result.agent_run),
        gitleaks_result=result.gitleaks_result,
        security_work_order_id=result.security_work_order_id,
    )
