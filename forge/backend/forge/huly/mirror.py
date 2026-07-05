"""Mirror sync orchestration — decides Huly vs. fallback task_tracking.

When a Feature Node is approved, this module pushes it to the appropriate
task-tracking surface:
- If ``FORGE_HULY_ENABLED=true``: push to Huly API as an epic
  (VAL-BLUEPRINT-008, VAL-CROSS-028).
- If Huly is disabled (default on this host): insert into the
  ``task_tracking`` table in Forge Postgres (VAL-BLUEPRINT-019,
  VAL-CROSS-032).

CRITICAL: Huly sync failure does NOT block approval and does NOT roll back
the Forge transaction (VAL-BLUEPRINT-018). Failures are logged as audit
events with ``action='sync_failed'`` and the approval proceeds regardless.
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
    log_event,
)
from forge.config import settings
from forge.huly.client import HulyClient, HulyPushError
from forge.models.feature_node import FeatureNode
from forge.models.task_tracking import TaskTracking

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
) -> TaskTracking:
    """Insert a row into the task_tracking fallback table.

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
        await session.flush()
        return row

    row = TaskTracking(
        entity_type=entity_type,
        entity_id=entity_id,
        title=title,
        huly_equivalent_field=huly_equivalent_field,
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
