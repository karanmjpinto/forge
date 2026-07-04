"""Audit event routes — read-only query surface over the append-only audit log.

The audit_events table is append-only (forge_app cannot UPDATE/DELETE, see
init.sql / VAL-REQ-028). This router exposes a read-only list endpoint
filtered by entity_type / entity_id, useful for the audit dashboard (M6)
and for verifying that operations emitted audit events.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db import get_session
from forge.models.audit import AuditEvent

router = APIRouter(prefix="/api/audit", tags=["audit"])


class AuditEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    entity_type: str
    entity_id: UUID
    action: str
    actor: str
    # The ORM attribute is `meta` (mapped to the `metadata` DB column);
    # expose it as `metadata` in the API response.
    metadata: dict[str, Any] | None = Field(default=None, validation_alias="meta")
    created_at: datetime


@router.get(
    "",
    response_model=list[AuditEventOut],
    summary="List audit events (filterable by entity)",
)
async def list_audit_events(
    entity_type: str | None = Query(default=None),
    entity_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[AuditEvent]:
    """Return audit events, newest first, optionally filtered by entity."""
    stmt = select(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    if entity_type is not None:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    stmt = stmt.limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())
