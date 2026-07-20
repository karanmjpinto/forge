"""Agent Run API — list, retrieve, and execute Work Orders (M4).

Endpoints:
- GET    /api/agent-runs             — list agent runs (filter by work_order_id, status)
- GET    /api/agent-runs/{id}        — retrieve a single agent run
- POST   /api/agent-runs/{id}/merge  — record a merge event (M6, VAL-GOV-014)

The execute endpoint is on the Work Orders router:
- POST   /api/work-orders/{id}/execute — trigger execution with gitleaks pre-flight

Agent Runs are created by the execution pipeline. The first step is always
the Gitleaks pre-flight scan (NFR4 / VAL-EXEC-002). If secrets are detected,
the run is blocked and a security Work Order is filed (VAL-EXEC-003).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import ACTION_MERGED, ENTITY_AGENT_RUN, log_event
from forge.db import get_session
from forge.models.agent_run import AgentRun

from .agent_run_schemas import AgentRunListItem, AgentRunOut

router = APIRouter(prefix="/api/agent-runs", tags=["agent-runs"])


# ---------------------------------------------------------------------------
# GET /api/agent-runs  (list, filterable)
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[AgentRunListItem],
    summary="List Agent Runs (filterable by work_order_id and status)",
)
async def list_agent_runs(
    work_order_id: UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[AgentRun]:
    """List all Agent Runs, optionally filtered by ``work_order_id`` or
    ``status``."""
    stmt = select(AgentRun).order_by(AgentRun.started_at.desc().nullslast())
    if work_order_id is not None:
        stmt = stmt.where(AgentRun.work_order_id == work_order_id)
    if status_filter is not None:
        stmt = stmt.where(AgentRun.status == status_filter)
    result = await session.execute(stmt)
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# GET /api/agent-runs/{id}
# ---------------------------------------------------------------------------


@router.get(
    "/{run_id}",
    response_model=AgentRunOut,
    summary="Retrieve a single Agent Run with full details",
)
async def get_agent_run(
    run_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> AgentRun:
    """Return the full Agent Run detail including ``gitleaks_status``,
    ``diff``, ``status``, and model routing information."""
    run = await session.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"agent_run {run_id} not found",
        )
    return run


# ---------------------------------------------------------------------------
# POST /api/agent-runs/{id}/merge  (M6 — VAL-GOV-014, VAL-GOV-003)
# ---------------------------------------------------------------------------


class MergeRequest(BaseModel):
    """POST /api/agent-runs/{id}/merge request body."""
    commit_hash: str = Field(
        ...,
        min_length=7,
        description="Git commit hash of the merged commit.",
    )
    actor: str = Field(
        default="system",
        min_length=1,
        description="Who performed the merge (for audit).",
    )


@router.post(
    "/{run_id}/merge",
    response_model=AgentRunOut,
    summary="Record a merge event for an agent run (M6 — VAL-GOV-014)",
)
async def merge_agent_run(
    run_id: UUID,
    payload: MergeRequest,
    session: AsyncSession = Depends(get_session),
) -> AgentRun:
    """Record that an agent run's diff was merged into the target repo.

    This:
    - Sets ``agent_runs.commit_hash``, ``merged_at``, and ``merged_by``.
    - Emits an audit event with ``action='merged'`` and metadata containing
      the commit hash (VAL-GOV-014, VAL-GOV-003).
    - Enables the reverse trace query ``GET /api/trace?commit_hash={hash}``
      to traverse from the commit back to the originating Requirement
      (VAL-GOV-003, VAL-CROSS-023).

    The agent run must have ``status='success'`` (you can't merge a
    failed/blocked run).
    """
    run = await session.get(AgentRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"agent_run {run_id} not found",
        )
    if run.status != "success":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"agent_run {run_id} has status '{run.status}' — "
                "only 'success' runs can be merged."
            ),
        )
    run.commit_hash = payload.commit_hash
    run.merged_at = datetime.now(UTC)
    run.merged_by = payload.actor
    await session.flush()

    # Audit event for the merge (VAL-GOV-014: 'merge event').
    await log_event(
        session,
        entity_type=ENTITY_AGENT_RUN,
        entity_id=run.id,
        action=ACTION_MERGED,
        actor=payload.actor,
        metadata={
            "commit_hash": payload.commit_hash,
            "work_order_id": str(run.work_order_id),
            "merged_at": run.merged_at.isoformat() if run.merged_at else None,
        },
    )
    await session.commit()
    await session.refresh(run)
    return run
