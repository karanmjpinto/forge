"""Audit event routes — read-only query surface over the append-only audit log.

The audit_events table is append-only (forge_app cannot UPDATE/DELETE, see
init.sql / VAL-REQ-028 / VAL-GOV-004). This router exposes a read-only
list endpoint filtered by entity_type / entity_id (VAL-GOV-005) and by
commit_hash in the metadata JSONB (VAL-GOV-006), with chronological
ascending/descending sort (VAL-GOV-018).

There is intentionally NO PUT/PATCH/DELETE endpoint on audit_events
(VAL-CROSS-027). The audit log is append-only at both the DB and API
surface.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import asc, desc, select, text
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
    summary="List audit events (filterable by entity and commit hash)",
)
async def list_audit_events(
    entity_type: str | None = Query(default=None),
    entity_id: UUID | None = Query(default=None),
    commit_hash: str | None = Query(
        default=None,
        description=(
            "Filter audit events whose metadata JSONB contains a "
            "'commit_hash' field matching this value (VAL-GOV-006)."
        ),
    ),
    sort: str = Query(
        default="desc",
        pattern="^(asc|desc)$",
        description=(
            "Sort order by created_at: 'asc' for chronological ascending "
            "(VAL-GOV-018), 'desc' (default) for newest first."
        ),
    ),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[AuditEvent]:
    """Return audit events, optionally filtered by entity or commit hash.

    - ``entity_type`` + ``entity_id``: filter by entity (VAL-GOV-005).
    - ``commit_hash``: filter by metadata->>'commit_hash' (VAL-GOV-006).
      Uses the GIN index on audit_events.metadata for fast lookup.
    - ``sort=asc``: chronological ascending order (VAL-GOV-018).
    - ``sort=desc``: newest first (default).
    """
    order_col = AuditEvent.created_at
    stmt = select(AuditEvent)
    if entity_type is not None:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    if commit_hash is not None:
        # JSONB containment: metadata @> '{"commit_hash": "<value>"}'
        # Leverages the GIN index (audit_events_metadata_gin_idx).
        # Cast the bind param to jsonb so the @> operator type-checks.
        stmt = stmt.where(
            text("audit_events.metadata @> (:commit_filter)::jsonb").bindparams(
                commit_filter=f'{{"commit_hash": "{commit_hash}"}}'
            )
        )
    stmt = stmt.order_by(
        asc(order_col) if sort == "asc" else desc(order_col),
        asc(AuditEvent.id) if sort == "asc" else desc(AuditEvent.id),
    )
    stmt = stmt.limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


@router.get(
    "/by-commit/{commit_hash}",
    response_model=list[AuditEventOut],
    summary="List audit events by commit hash (VAL-GOV-006)",
)
async def list_audit_events_by_commit(
    commit_hash: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[AuditEvent]:
    """Return audit events whose metadata contains the given commit hash.

    This is a convenience path-style variant of ``?commit_hash=...`` for
    the assertion VAL-GOV-006 evidence (``GET /api/audit/by-commit/{hash}``).
    Results are chronologically ordered (ascending) so the full audit
    trail for a commit can be reconstructed (VAL-GOV-018).
    """
    stmt = (
        select(AuditEvent)
        .where(
            text("audit_events.metadata @> (:commit_filter)::jsonb").bindparams(
                commit_filter=f'{{"commit_hash": "{commit_hash}"}}'
            )
        )
        .order_by(AuditEvent.created_at.asc(), AuditEvent.id.asc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# Explicit 405 for mutation methods (VAL-CROSS-027)
# ---------------------------------------------------------------------------
# FastAPI will return 405 by default for PUT/PATCH/DELETE on routes that
# only declare GET. The audit_events table also rejects UPDATE/DELETE at
# the DB level (init.sql REVOKE, VAL-GOV-004). To make the API surface
# explicit and provide a clear error message, we declare stub handlers
# that always return 405.


@router.put(
    "/{event_id}",
    summary="Mutation not allowed — audit log is append-only (VAL-CROSS-027)",
)
async def update_audit_event_denied(event_id: int) -> None:
    raise HTTPException(
        status_code=405,
        detail=(
            "Method Not Allowed: audit_events is append-only. "
            "UPDATE is not permitted on the audit log (VAL-GOV-004, VAL-CROSS-027)."
        ),
    )


@router.patch(
    "/{event_id}",
    summary="Mutation not allowed — audit log is append-only (VAL-CROSS-027)",
)
async def patch_audit_event_denied(event_id: int) -> None:
    raise HTTPException(
        status_code=405,
        detail=(
            "Method Not Allowed: audit_events is append-only. "
            "PATCH is not permitted on the audit log (VAL-GOV-004, VAL-CROSS-027)."
        ),
    )


@router.delete(
    "/{event_id}",
    summary="Mutation not allowed — audit log is append-only (VAL-CROSS-027)",
)
async def delete_audit_event_denied(event_id: int) -> None:
    raise HTTPException(
        status_code=405,
        detail=(
            "Method Not Allowed: audit_events is append-only. "
            "DELETE is not permitted on the audit log (VAL-GOV-004, VAL-CROSS-027)."
        ),
    )
