"""Task Tracking API — query the Huly fallback mirror table.

This endpoint exposes the ``task_tracking`` table (the Huly fallback) so
validators and the Next.js TaskBoard can verify that approved Feature Nodes
and Work Orders have been mirrored correctly
(VAL-BLUEPRINT-019, VAL-CROSS-032).

Endpoints:
- GET /api/task-tracking           — list entries (filter by entity_type, status)
- GET /api/task-tracking/{id}      — retrieve a single entry
- GET /api/task-tracking/by-entity — look up by (entity_type, entity_id)
- GET /api/task-tracking/counts    — entity count comparison (VAL-CROSS-031)

All endpoints are read-only — the task_tracking table is written to by the
mirror sync logic only, never by direct API mutation.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db import get_session
from forge.models.feature_node import FeatureNode
from forge.models.task_tracking import TaskTracking
from forge.models.work_order import WorkOrder

router = APIRouter(prefix="/api/task-tracking", tags=["task-tracking"])


class TaskTrackingOut(BaseModel):
    """Response schema for a task_tracking entry."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entity_type: str
    entity_id: UUID
    title: str
    huly_equivalent_field: str | None = None
    huly_id: str | None = None
    parent_huly_id: str | None = None
    status: str
    assignee: str | None = None
    comments: list | None = None
    created_at: object
    updated_at: object


class EntityCounts(BaseModel):
    """Entity count comparison between Forge Postgres and the mirror.

    Used for VAL-CROSS-031: Forge Postgres is canonical — entity counts
    match between stores. The mirror is either Huly (when enabled) or the
    task_tracking fallback table.
    """

    forge_approved_feature_nodes: int
    forge_work_orders: int
    mirror_epics: int
    mirror_tasks: int
    epics_match: bool
    tasks_match: bool
    mirror_target: str


@router.get(
    "",
    response_model=list[TaskTrackingOut],
    summary="List task_tracking entries (Huly fallback mirror)",
)
async def list_task_tracking(
    entity_type: str | None = Query(default=None, description="Filter: feature_node | work_order"),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[TaskTracking]:
    stmt = select(TaskTracking).order_by(TaskTracking.created_at.desc())
    if entity_type is not None:
        stmt = stmt.where(TaskTracking.entity_type == entity_type)
    if status_filter is not None:
        stmt = stmt.where(TaskTracking.status == status_filter)
    result = await session.execute(stmt)
    return list(result.scalars().all())


@router.get(
    "/by-entity",
    response_model=TaskTrackingOut,
    summary="Look up a task_tracking entry by (entity_type, entity_id)",
)
async def get_by_entity(
    entity_type: str = Query(..., description="feature_node | work_order"),
    entity_id: UUID = Query(...),
    session: AsyncSession = Depends(get_session),
) -> TaskTracking:
    stmt = select(TaskTracking).where(
        TaskTracking.entity_type == entity_type,
        TaskTracking.entity_id == entity_id,
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no task_tracking entry for {entity_type}/{entity_id}",
        )
    return row


@router.get(
    "/counts",
    response_model=EntityCounts,
    summary="Compare entity counts between Forge Postgres and the mirror (VAL-CROSS-031)",
)
async def get_entity_counts(
    session: AsyncSession = Depends(get_session),
) -> EntityCounts:
    """Compare entity counts between Forge Postgres (canonical) and the
    task-tracking mirror (Huly or fallback).

    VAL-CROSS-031: Forge Postgres is canonical — entity counts match
    between stores. The count of approved Feature Nodes in Forge Postgres
    equals the count of epics in the mirror, and the count of Work Orders
    equals the count of tasks in the mirror.
    """
    from forge.config import settings

    # Forge Postgres counts (canonical source of truth).
    approved_fn_count = await session.scalar(
        select(func.count()).select_from(FeatureNode).where(
            FeatureNode.status == "approved"
        )
    )
    wo_count = await session.scalar(
        select(func.count()).select_from(WorkOrder)
    )

    # Mirror counts (task_tracking serves as both fallback and Huly ID
    # mapping, so it always reflects the mirror state).
    epic_count = await session.scalar(
        select(func.count()).select_from(TaskTracking).where(
            TaskTracking.entity_type == "feature_node"
        )
    )
    task_count = await session.scalar(
        select(func.count()).select_from(TaskTracking).where(
            TaskTracking.entity_type == "work_order"
        )
    )

    approved_fn_count = int(approved_fn_count or 0)
    wo_count = int(wo_count or 0)
    epic_count = int(epic_count or 0)
    task_count = int(task_count or 0)

    return EntityCounts(
        forge_approved_feature_nodes=approved_fn_count,
        forge_work_orders=wo_count,
        mirror_epics=epic_count,
        mirror_tasks=task_count,
        epics_match=approved_fn_count == epic_count,
        tasks_match=wo_count == task_count,
        mirror_target="huly" if settings.huly_enabled else "fallback",
    )


@router.get(
    "/{entry_id}",
    response_model=TaskTrackingOut,
    summary="Retrieve a single task_tracking entry",
)
async def get_task_tracking(
    entry_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> TaskTracking:
    row = await session.get(TaskTracking, entry_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"task_tracking {entry_id} not found",
        )
    return row
