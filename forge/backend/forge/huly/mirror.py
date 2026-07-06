"""Mirror sync orchestration — decides Huly vs. fallback task_tracking.

When a Feature Node is approved, this module pushes it to the appropriate
task-tracking surface:
- If ``FORGE_HULY_ENABLED=true``: push to Huly API as an epic
  (VAL-BLUEPRINT-008, VAL-CROSS-028).
- If Huly is disabled (default on this host): insert into the
  ``task_tracking`` table in Forge Postgres (VAL-BLUEPRINT-019,
  VAL-CROSS-032).

When a Work Order is created, this module similarly pushes it as a task
linked to the parent Feature Node's epic (VAL-WORKORDER-008,
VAL-CROSS-029).

CRITICAL: Huly sync failure does NOT block approval/creation and does NOT
roll back the Forge transaction (VAL-BLUEPRINT-018, VAL-WORKORDER-018).
Failures are logged as audit events with ``action='sync_failed'`` and the
approval/creation proceeds regardless.

The ``task_tracking`` table is ALWAYS written to (even when Huly is
enabled) so that:
1. The Huly-side ID mapping is persisted in Forge (for epic→task linking).
2. Entity counts can be compared between Forge and the mirror
   (VAL-CROSS-031).
3. The fallback TaskBoard always has data (VAL-CROSS-032).
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import (
    ACTION_SYNC_FAILED,
    ACTION_SYNCED,
    ENTITY_FEATURE_NODE,
    ENTITY_TASK_TRACKING,
    ENTITY_WORK_ORDER,
    log_event,
)
from forge.config import settings
from forge.huly.client import HulyClient, HulyPushError
from forge.models.feature_node import FeatureNode
from forge.models.task_tracking import TaskTracking
from forge.models.work_order import WorkOrder

logger = logging.getLogger(__name__)

# Huly equivalent field names for the task_tracking table.
_HULY_EPIC = "epic"
_HULY_TASK = "task"


async def _insert_fallback_entry(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_id: UUID,
    title: str,
    huly_equivalent_field: str,
    huly_id: str | None = None,
    parent_huly_id: str | None = None,
) -> TaskTracking:
    """Insert a row into the task_tracking fallback/mapping table.

    Idempotent: if a row already exists for the same (entity_type, entity_id),
    it is updated in place rather than duplicated.
    """
    existing = await session.execute(
        select(TaskTracking).where(
            TaskTracking.entity_type == entity_type,
            TaskTracking.entity_id == entity_id,
        )
    )
    row = existing.scalar_one_or_none()
    if row is not None:
        # Update title/status if the node was re-approved after a change.
        row.title = title
        row.huly_equivalent_field = huly_equivalent_field
        row.status = "todo"
        if huly_id is not None:
            row.huly_id = huly_id
        if parent_huly_id is not None:
            row.parent_huly_id = parent_huly_id
        await session.flush()
        return row

    row = TaskTracking(
        entity_type=entity_type,
        entity_id=entity_id,
        title=title,
        huly_equivalent_field=huly_equivalent_field,
        huly_id=huly_id,
        parent_huly_id=parent_huly_id,
        status="todo",
    )
    session.add(row)
    await session.flush()
    return row


async def _push_to_huly(
    node: FeatureNode,
) -> str:
    """Push a single Feature Node to Huly as an epic.

    Returns the Huly epic ID. Raises ``HulyPushError`` on failure — the
    caller catches and logs without blocking approval.
    """
    client = HulyClient(
        base_url=settings.huly_url,
    )
    return client.push_epic(
        forge_entity_id=node.id,
        title=node.name,
        description=node.description,
        requirement_id=node.requirement_id,
    )


async def sync_feature_node(
    session: AsyncSession,
    node: FeatureNode,
    *,
    actor: str = "system",
) -> dict[str, str | bool]:
    """Sync a single approved Feature Node to the task-tracking mirror.

    This is the core mirror function called after a Feature Node is approved.
    It routes to Huly (if enabled) or the fallback task_tracking table.

    Returns a result dict with keys:
        - ``target``: "huly" or "fallback"
        - ``synced``: True on success
        - ``huly_id``: Huly epic ID (if Huly path) or ""
        - ``error``: error message on failure or ""

    CRITICAL: This function NEVER raises. If the sync fails, it logs an
    audit event and returns ``synced=False``. The caller's transaction
    (the approval) is not rolled back (VAL-BLUEPRINT-018).
    """
    result: dict[str, str | bool] = {
        "target": "fallback",
        "synced": False,
        "huly_id": "",
        "error": "",
    }

    if settings.huly_enabled:
        result["target"] = "huly"
        try:
            huly_id = await _push_to_huly(node)
            result["synced"] = True
            result["huly_id"] = huly_id
            await log_event(
                session,
                entity_type=ENTITY_FEATURE_NODE,
                entity_id=node.id,
                action=ACTION_SYNCED,
                actor=actor,
                metadata={
                    "mirror_target": "huly",
                    "huly_epic_id": huly_id,
                    "feature_node_name": node.name,
                    "requirement_id": str(node.requirement_id),
                },
            )
            # Also record in task_tracking so the huly_id mapping is
            # persisted for epic→task linking and entity count matching
            # (VAL-CROSS-031).
            await _insert_fallback_entry(
                session,
                entity_type="feature_node",
                entity_id=node.id,
                title=node.name,
                huly_equivalent_field=_HULY_EPIC,
                huly_id=huly_id,
            )
            return result
        except HulyPushError as exc:
            result["error"] = str(exc)
            logger.warning("Huly sync failed for feature_node %s: %s", node.id, exc)
            # Log the sync failure but DO NOT raise — fall through to
            # the fallback path so the node still appears in the
            # task_tracking board (VAL-BLUEPRINT-018, VAL-BLUEPRINT-019).
            await log_event(
                session,
                entity_type=ENTITY_FEATURE_NODE,
                entity_id=node.id,
                action=ACTION_SYNC_FAILED,
                actor=actor,
                metadata={
                    "mirror_target": "huly",
                    "error": str(exc),
                    "feature_node_name": node.name,
                    "requirement_id": str(node.requirement_id),
                    "fallback_activated": True,
                },
            )
            # Fall through to fallback below.
    else:
        result["target"] = "fallback"

    # Fallback path: insert into task_tracking table.
    try:
        row = await _insert_fallback_entry(
            session,
            entity_type="feature_node",
            entity_id=node.id,
            title=node.name,
            huly_equivalent_field=_HULY_EPIC,
        )
        result["synced"] = True
        result["target"] = "fallback"
        await log_event(
            session,
            entity_type=ENTITY_TASK_TRACKING,
            entity_id=row.id,
            action=ACTION_SYNCED,
            actor=actor,
            metadata={
                "mirror_target": "fallback",
                "feature_node_id": str(node.id),
                "feature_node_name": node.name,
                "requirement_id": str(node.requirement_id),
                "task_tracking_id": str(row.id),
                "huly_equivalent": _HULY_EPIC,
            },
        )
    except Exception as exc:  # noqa: BLE001
        result["synced"] = False
        result["error"] = str(exc)
        logger.error("Fallback task_tracking insert failed for %s: %s", node.id, exc)
        await log_event(
            session,
            entity_type=ENTITY_FEATURE_NODE,
            entity_id=node.id,
            action=ACTION_SYNC_FAILED,
            actor=actor,
            metadata={
                "mirror_target": "fallback",
                "error": str(exc),
                "feature_node_name": node.name,
                "requirement_id": str(node.requirement_id),
            },
        )

    return result


# ---------------------------------------------------------------------------
# Work Order sync (M3 — VAL-WORKORDER-008, VAL-WORKORDER-018,
#                   VAL-CROSS-029, VAL-CROSS-031, VAL-CROSS-032)
# ---------------------------------------------------------------------------


async def _lookup_parent_huly_id(
    session: AsyncSession,
    feature_node_id: UUID,
) -> str | None:
    """Look up the Huly epic ID for a Feature Node from task_tracking.

    This reads from the task_tracking mapping table (written by
    ``sync_feature_node``). It does NOT read from Huly — the one-way
    mirror principle is preserved (VAL-CROSS-030).
    """
    result = await session.execute(
        select(TaskTracking).where(
            TaskTracking.entity_type == "feature_node",
            TaskTracking.entity_id == feature_node_id,
        )
    )
    row = result.scalar_one_or_none()
    if row is not None:
        return row.huly_id
    return None


async def _push_work_order_to_huly(
    work_order: WorkOrder,
    parent_epic_huly_id: str,
) -> str:
    """Push a single Work Order to Huly as a task under the parent epic.

    Returns the Huly task ID. Raises ``HulyPushError`` on failure — the
    caller catches and logs without blocking Work Order creation.
    """
    client = HulyClient(base_url=settings.huly_url)
    return client.push_task(
        forge_entity_id=work_order.id,
        title=work_order.title,
        description=work_order.implementation_plan,
        parent_epic_huly_id=parent_epic_huly_id,
        feature_node_id=work_order.feature_node_id,
    )


async def sync_work_order(
    session: AsyncSession,
    work_order: WorkOrder,
    *,
    actor: str = "system",
) -> dict[str, str | bool]:
    """Sync a newly created Work Order to the task-tracking mirror.

    This is called after Work Order creation to push it to Huly as a task
    (linked to the parent Feature Node's epic) or the fallback
    task_tracking table.

    Returns a result dict with keys:
        - ``target``: "huly" or "fallback"
        - ``synced``: True on success
        - ``huly_id``: Huly task ID (if Huly path) or ""
        - ``parent_huly_id``: Huly epic ID the task is linked to, or ""
        - ``error``: error message on failure or ""

    CRITICAL: This function NEVER raises. If the sync fails, it logs an
    audit event and returns ``synced=False``. The caller's transaction
    (the Work Order creation) is not rolled back
    (VAL-WORKORDER-018).
    """
    result: dict[str, str | bool] = {
        "target": "fallback",
        "synced": False,
        "huly_id": "",
        "parent_huly_id": "",
        "error": "",
    }

    # Look up the parent Feature Node's Huly epic ID from task_tracking.
    parent_huly_id = await _lookup_parent_huly_id(
        session, work_order.feature_node_id
    )

    if settings.huly_enabled:
        result["target"] = "huly"
        # If we can't find the parent epic's Huly ID, we can't link the
        # task. Fall through to fallback.
        if parent_huly_id is None:
            result["error"] = (
                "Parent Feature Node has no Huly epic ID in task_tracking — "
                "cannot link task to epic. Falling back to task_tracking."
            )
            logger.warning(
                "Work Order %s: parent feature_node %s has no huly_id — "
                "using fallback",
                work_order.id,
                work_order.feature_node_id,
            )
            await log_event(
                session,
                entity_type=ENTITY_WORK_ORDER,
                entity_id=work_order.id,
                action=ACTION_SYNC_FAILED,
                actor=actor,
                metadata={
                    "mirror_target": "huly",
                    "error": result["error"],
                    "work_order_title": work_order.title,
                    "feature_node_id": str(work_order.feature_node_id),
                    "fallback_activated": True,
                },
            )
            # Fall through to fallback below.
        else:
            result["parent_huly_id"] = parent_huly_id
            try:
                huly_id = await _push_work_order_to_huly(
                    work_order, parent_huly_id
                )
                result["synced"] = True
                result["huly_id"] = huly_id
                await log_event(
                    session,
                    entity_type=ENTITY_WORK_ORDER,
                    entity_id=work_order.id,
                    action=ACTION_SYNCED,
                    actor=actor,
                    metadata={
                        "mirror_target": "huly",
                        "huly_task_id": huly_id,
                        "parent_huly_epic_id": parent_huly_id,
                        "work_order_title": work_order.title,
                        "feature_node_id": str(work_order.feature_node_id),
                    },
                )
                # Also record in task_tracking for count matching and
                # mapping persistence (VAL-CROSS-031).
                await _insert_fallback_entry(
                    session,
                    entity_type="work_order",
                    entity_id=work_order.id,
                    title=work_order.title,
                    huly_equivalent_field=_HULY_TASK,
                    huly_id=huly_id,
                    parent_huly_id=parent_huly_id,
                )
                return result
            except HulyPushError as exc:
                result["error"] = str(exc)
                logger.warning(
                    "Huly sync failed for work_order %s: %s",
                    work_order.id,
                    exc,
                )
                await log_event(
                    session,
                    entity_type=ENTITY_WORK_ORDER,
                    entity_id=work_order.id,
                    action=ACTION_SYNC_FAILED,
                    actor=actor,
                    metadata={
                        "mirror_target": "huly",
                        "error": str(exc),
                        "work_order_title": work_order.title,
                        "feature_node_id": str(work_order.feature_node_id),
                        "fallback_activated": True,
                    },
                )
                # Fall through to fallback below.
    else:
        result["target"] = "fallback"

    # Fallback path: insert into task_tracking table.
    try:
        row = await _insert_fallback_entry(
            session,
            entity_type="work_order",
            entity_id=work_order.id,
            title=work_order.title,
            huly_equivalent_field=_HULY_TASK,
            parent_huly_id=parent_huly_id,
        )
        result["synced"] = True
        result["target"] = "fallback"
        if parent_huly_id is not None:
            result["parent_huly_id"] = parent_huly_id
        await log_event(
            session,
            entity_type=ENTITY_TASK_TRACKING,
            entity_id=row.id,
            action=ACTION_SYNCED,
            actor=actor,
            metadata={
                "mirror_target": "fallback",
                "work_order_id": str(work_order.id),
                "work_order_title": work_order.title,
                "feature_node_id": str(work_order.feature_node_id),
                "task_tracking_id": str(row.id),
                "huly_equivalent": _HULY_TASK,
                "parent_huly_id": parent_huly_id or "",
            },
        )
    except Exception as exc:  # noqa: BLE001
        result["synced"] = False
        result["error"] = str(exc)
        logger.error(
            "Fallback task_tracking insert failed for work_order %s: %s",
            work_order.id,
            exc,
        )
        await log_event(
            session,
            entity_type=ENTITY_WORK_ORDER,
            entity_id=work_order.id,
            action=ACTION_SYNC_FAILED,
            actor=actor,
            metadata={
                "mirror_target": "fallback",
                "error": str(exc),
                "work_order_title": work_order.title,
                "feature_node_id": str(work_order.feature_node_id),
            },
        )

    return result
