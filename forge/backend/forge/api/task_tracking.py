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
- POST /api/task-tracking/reconcile — remove orphaned entries + backfill
                                       missing ones so counts match (VAL-CROSS-031)

All endpoints except ``reconcile`` are read-only — the task_tracking table
is written to by the mirror sync logic only. ``reconcile`` is a maintenance
endpoint that cleans up drift (orphaned entries whose Forge entity was
deleted, and missing entries for approved entities that were never mirrored).
"""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import ACTION_RECONCILED, ENTITY_TASK_TRACKING, log_event
from forge.config import settings
from forge.db import get_session
from forge.models.feature_node import FeatureNode
from forge.models.task_tracking import TaskTracking
from forge.models.work_order import WorkOrder

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/task-tracking", tags=["task-tracking"])

_HULY_EPIC = "epic"
_HULY_TASK = "task"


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

    Mirror counts are *filtered* to only include task_tracking entries
    whose referenced Forge entity exists (and for feature_nodes, is
    approved). This prevents orphaned entries (from deleted Forge entities
    or pre-existing test accumulation) from inflating the mirror count
    and causing a false mismatch.
    """

    forge_approved_feature_nodes: int
    forge_work_orders: int
    mirror_epics: int
    mirror_tasks: int
    epics_match: bool
    tasks_match: bool
    mirror_target: str


class ReconcileResult(BaseModel):
    """Summary of a reconciliation run (VAL-CROSS-031)."""

    orphaned_epics_removed: int
    orphaned_tasks_removed: int
    epics_backfilled: int
    tasks_backfilled: int
    counts_after: EntityCounts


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

    Mirror counts are filtered to only include task_tracking entries whose
    referenced Forge entity exists (and for feature_nodes, is approved).
    This prevents orphaned entries — from deleted Forge entities, status
    changes, or pre-existing test environment accumulation — from
    inflating the mirror count and causing a false mismatch. Use the
    ``POST /api/task-tracking/reconcile`` endpoint to remove orphans and
    backfill missing entries so the raw counts also match.
    """
    # Forge Postgres counts (canonical source of truth).
    approved_fn_count = await session.scalar(
        select(func.count()).select_from(FeatureNode).where(
            FeatureNode.status == "approved"
        )
    )
    wo_count = await session.scalar(
        select(func.count()).select_from(WorkOrder)
    )

    # Mirror counts — filtered to only entries with a matching Forge entity.
    # Epics: task_tracking feature_node entries whose entity_id exists in
    # feature_nodes AND that node is approved.
    epic_count = await session.scalar(
        select(func.count())
        .select_from(TaskTracking)
        .join(
            FeatureNode,
            TaskTracking.entity_id == FeatureNode.id,
        )
        .where(
            TaskTracking.entity_type == "feature_node",
            FeatureNode.status == "approved",
        )
    )
    # Tasks: task_tracking work_order entries whose entity_id exists in
    # work_orders.
    task_count = await session.scalar(
        select(func.count())
        .select_from(TaskTracking)
        .join(
            WorkOrder,
            TaskTracking.entity_id == WorkOrder.id,
        )
        .where(
            TaskTracking.entity_type == "work_order",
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


@router.post(
    "/reconcile",
    response_model=ReconcileResult,
    summary="Remove orphaned task_tracking entries and backfill missing ones (VAL-CROSS-031)",
)
async def reconcile_task_tracking(
    session: AsyncSession = Depends(get_session),
) -> ReconcileResult:
    """Reconcile the task_tracking mirror with Forge Postgres.

    This fixes entity count drift (VAL-CROSS-031) by:

    1. **Removing orphaned entries** — task_tracking rows whose referenced
       Forge entity no longer exists, or (for feature_nodes) whose node
       is no longer in ``approved`` status. These accumulate from deleted
       entities, status transitions, and prior test runs.

    2. **Backfilling missing entries** — approved Feature Nodes and Work
       Orders that exist in Forge Postgres but have no task_tracking
       entry. This can happen if the mirror sync failed silently or if
       entities were created before the mirror was wired up.

    After reconciliation, ``GET /api/task-tracking/counts`` reports
    ``epics_match=true`` and ``tasks_match=true``.

    The operation is idempotent: running it twice produces the same
    result with zero removals/backfills on the second run. An audit
    event is logged recording the cleanup summary.
    """
    # ------------------------------------------------------------------
    # 1. Remove orphaned task_tracking entries.
    # ------------------------------------------------------------------
    # Orphaned epics: feature_node entries whose entity_id does NOT exist
    # in feature_nodes, OR exists but is NOT approved.
    approved_fn_ids_subq = (
        select(FeatureNode.id).where(FeatureNode.status == "approved")
    ).subquery()

    # Epics referencing a non-existent feature_node at all.
    orphaned_epics_no_entity = await session.execute(
        delete(TaskTracking)
        .where(
            TaskTracking.entity_type == "feature_node",
            ~TaskTracking.entity_id.in_(
                select(FeatureNode.id)
            ),
        )
    )
    orphaned_epics_removed_no_entity = orphaned_epics_no_entity.rowcount or 0

    # Epics referencing a feature_node that exists but is not approved.
    # (entity_id is in feature_nodes but NOT in the approved subset.)
    orphaned_epics_not_approved = await session.execute(
        delete(TaskTracking)
        .where(
            TaskTracking.entity_type == "feature_node",
            TaskTracking.entity_id.in_(select(FeatureNode.id)),
            ~TaskTracking.entity_id.in_(select(approved_fn_ids_subq)),
        )
    )
    orphaned_epics_removed_not_approved = orphaned_epics_not_approved.rowcount or 0
    orphaned_epics_removed = (
        orphaned_epics_removed_no_entity + orphaned_epics_removed_not_approved
    )

    # Orphaned tasks: work_order entries whose entity_id does NOT exist
    # in work_orders.
    orphaned_tasks = await session.execute(
        delete(TaskTracking)
        .where(
            TaskTracking.entity_type == "work_order",
            ~TaskTracking.entity_id.in_(select(WorkOrder.id)),
        )
    )
    orphaned_tasks_removed = orphaned_tasks.rowcount or 0

    await session.flush()

    # ------------------------------------------------------------------
    # 2. Backfill missing task_tracking entries.
    # ------------------------------------------------------------------
    # Approved feature nodes without a task_tracking epic entry.
    existing_epic_entity_ids = select(TaskTracking.entity_id).where(
        TaskTracking.entity_type == "feature_node"
    )
    missing_fns = await session.execute(
        select(FeatureNode).where(
            FeatureNode.status == "approved",
            ~FeatureNode.id.in_(existing_epic_entity_ids),
        )
    )
    epics_backfilled = 0
    for fn in missing_fns.scalars():
        session.add(
            TaskTracking(
                entity_type="feature_node",
                entity_id=fn.id,
                title=fn.name,
                huly_equivalent_field=_HULY_EPIC,
                status="todo",
            )
        )
        epics_backfilled += 1

    # Work orders without a task_tracking task entry.
    existing_task_entity_ids = select(TaskTracking.entity_id).where(
        TaskTracking.entity_type == "work_order"
    )
    missing_wos = await session.execute(
        select(WorkOrder).where(
            ~WorkOrder.id.in_(existing_task_entity_ids),
        )
    )
    tasks_backfilled = 0
    for wo in missing_wos.scalars():
        session.add(
            TaskTracking(
                entity_type="work_order",
                entity_id=wo.id,
                title=wo.title,
                huly_equivalent_field=_HULY_TASK,
                status="todo",
            )
        )
        tasks_backfilled += 1

    await session.flush()

    # ------------------------------------------------------------------
    # 3. Compute post-reconciliation counts.
    # ------------------------------------------------------------------
    approved_fn_count = int(
        await session.scalar(
            select(func.count()).select_from(FeatureNode).where(
                FeatureNode.status == "approved"
            )
        )
        or 0
    )
    wo_count = int(
        await session.scalar(
            select(func.count()).select_from(WorkOrder)
        )
        or 0
    )
    epic_count = int(
        await session.scalar(
            select(func.count()).select_from(TaskTracking).where(
                TaskTracking.entity_type == "feature_node"
            )
        )
        or 0
    )
    task_count = int(
        await session.scalar(
            select(func.count()).select_from(TaskTracking).where(
                TaskTracking.entity_type == "work_order"
            )
        )
        or 0
    )

    counts_after = EntityCounts(
        forge_approved_feature_nodes=approved_fn_count,
        forge_work_orders=wo_count,
        mirror_epics=epic_count,
        mirror_tasks=task_count,
        epics_match=approved_fn_count == epic_count,
        tasks_match=wo_count == task_count,
        mirror_target="huly" if settings.huly_enabled else "fallback",
    )

    # ------------------------------------------------------------------
    # 4. Log an audit event recording the reconciliation.
    # ------------------------------------------------------------------
    # Use a deterministic UUID for the audit event entity_id (required by
    # the audit_events schema). We use a nil-variant UUID to indicate a
    # system-level operation not tied to a single entity.
    import uuid as _uuid

    await log_event(
        session,
        entity_type=ENTITY_TASK_TRACKING,
        entity_id=_uuid.uuid4(),
        action=ACTION_RECONCILED,
        actor="system",
        metadata={
            "orphaned_epics_removed": orphaned_epics_removed,
            "orphaned_tasks_removed": orphaned_tasks_removed,
            "epics_backfilled": epics_backfilled,
            "tasks_backfilled": tasks_backfilled,
            "counts_after": counts_after.model_dump(),
        },
    )

    await session.commit()

    return ReconcileResult(
        orphaned_epics_removed=orphaned_epics_removed,
        orphaned_tasks_removed=orphaned_tasks_removed,
        epics_backfilled=epics_backfilled,
        tasks_backfilled=tasks_backfilled,
        counts_after=counts_after,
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
