"""Agent Run API — list, retrieve, and execute Work Orders (M4).

Endpoints:
- GET    /api/agent-runs             — list agent runs (filter by work_order_id, status)
- GET    /api/agent-runs/{id}        — retrieve a single agent run

The execute endpoint is on the Work Orders router:
- POST   /api/work-orders/{id}/execute — trigger execution with gitleaks pre-flight

Agent Runs are created by the execution pipeline. The first step is always
the Gitleaks pre-flight scan (NFR4 / VAL-EXEC-002). If secrets are detected,
the run is blocked and a security Work Order is filed (VAL-EXEC-003).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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
