"""Audit event logging — append-only recorder for all state transitions.

Every CRUD operation on a knowledge-graph entity emits an immutable audit
event. The ``audit_events`` table rejects UPDATE/DELETE for the application
role (enforced at the database level, see init.sql / VAL-REQ-028), so this
module only ever performs INSERTs.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from forge.models.audit import AuditEvent

ENTITY_REQUIREMENT = "requirement"
ENTITY_FEATURE_NODE = "feature_node"
ENTITY_TASK_TRACKING = "task_tracking"
ENTITY_WORK_ORDER = "work_order"
ENTITY_AGENT_RUN = "agent_run"
ACTION_CREATED = "created"
ACTION_UPDATED = "updated"
ACTION_ARCHIVED = "archived"
ACTION_APPROVED = "approved"
ACTION_REJECTED = "rejected"
ACTION_EXTRACTED = "extracted"
ACTION_SYNCED = "synced"
ACTION_SYNC_FAILED = "sync_failed"
ACTION_STATUS_CHANGED = "status_changed"
ACTION_RECONCILED = "reconciled"
ACTION_STARTED = "started"
ACTION_BLOCKED = "blocked"
ACTION_GITLEAKS_PASSED = "gitleaks_passed"
ACTION_FAILED = "failed"
ACTION_VALIDATED = "validated"
ACTION_ESCALATED = "escalated"
ACTION_MERGED = "merged"
ACTION_GATE_APPROVED = "gate_approved"
ACTION_GATE_REJECTED = "gate_rejected"
ACTION_GATE_CONFIG_UPDATED = "gate_config_updated"


async def log_event(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_id: UUID,
    action: str,
    actor: str,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Insert an immutable audit event row and flush it to the database.

    The caller's session controls the transaction boundary; the audit row is
    committed atomically with the entity change it records.
    """
    event = AuditEvent(
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        actor=actor,
        meta=metadata,
    )
    session.add(event)
    await session.flush()
    return event
