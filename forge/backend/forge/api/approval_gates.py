"""Settings API — Approval gates (M6 — Governance & Audit, VAL-GOV-007).

Endpoints:
- GET  /api/settings/approval-gates           — list all gate configs
- GET  /api/settings/approval-gates/{branch}  — get a single gate by branch
- PUT  /api/settings/approval-gates/{branch}  — upsert a gate config for a branch

Approval gates configure whether a Work Order requires human sign-off
before it can execute against a protected branch (e.g. ``main``). When
``enabled=True`` and ``require_sign_off=True`` for a branch, the
``POST /api/work-orders/{id}/execute`` endpoint blocks the run until a
human calls ``POST /api/work-orders/{id}/approve``.

Gate config changes are recorded as audit events
(``action='gate_config_updated'``) so governance changes are auditable
(VAL-GOV-014).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import ACTION_GATE_CONFIG_UPDATED, log_event
from forge.db import get_session
from forge.models.approval_gate import ApprovalGate

router = APIRouter(prefix="/api/settings", tags=["settings"])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ApprovalGateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    branch: str
    enabled: bool
    require_sign_off: bool
    updated_by: str
    created_at: datetime
    updated_at: datetime


class ApprovalGateUpsert(BaseModel):
    """PUT /api/settings/approval-gates/{branch} request body."""
    enabled: bool = Field(default=True)
    require_sign_off: bool = Field(default=True)
    updated_by: str = Field(
        default="system",
        min_length=1,
        description="Who is changing the gate config (for audit).",
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_gate_by_branch(
    session: AsyncSession, branch: str
) -> ApprovalGate | None:
    result = await session.execute(
        select(ApprovalGate).where(ApprovalGate.branch == branch)
    )
    return result.scalar_one_or_none()


async def get_gate_for_branch(
    session: AsyncSession, branch: str
) -> ApprovalGate:
    """Return the gate config for a branch, or a default-disabled gate.

    If no row exists for the branch, returns a transient (unsaved)
    ApprovalGate with ``enabled=False`` — i.e. no gate, execution is
    allowed. This is the safe default for unconfigured branches.
    """
    gate = await _get_gate_by_branch(session, branch)
    if gate is not None:
        return gate
    return ApprovalGate(
        branch=branch, enabled=False, require_sign_off=False, updated_by="system"
    )


# ---------------------------------------------------------------------------
# GET /api/settings/approval-gates
# ---------------------------------------------------------------------------


@router.get(
    "/approval-gates",
    response_model=list[ApprovalGateOut],
    summary="List all approval gate configurations (VAL-GOV-007)",
)
async def list_approval_gates(
    session: AsyncSession = Depends(get_session),
) -> list[ApprovalGate]:
    result = await session.execute(
        select(ApprovalGate).order_by(ApprovalGate.branch)
    )
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# GET /api/settings/approval-gates/{branch}
# ---------------------------------------------------------------------------


@router.get(
    "/approval-gates/{branch}",
    response_model=ApprovalGateOut,
    summary="Get the approval gate for a specific branch (VAL-GOV-007)",
)
async def get_approval_gate(
    branch: str,
    session: AsyncSession = Depends(get_session),
) -> ApprovalGate:
    gate = await _get_gate_by_branch(session, branch)
    if gate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No approval gate configured for branch '{branch}'",
        )
    return gate


# ---------------------------------------------------------------------------
# PUT /api/settings/approval-gates/{branch}
# ---------------------------------------------------------------------------


@router.put(
    "/approval-gates/{branch}",
    response_model=ApprovalGateOut,
    summary="Upsert the approval gate config for a branch (VAL-GOV-007)",
)
async def upsert_approval_gate(
    branch: str,
    payload: ApprovalGateUpsert,
    session: AsyncSession = Depends(get_session),
) -> ApprovalGate:
    """Create or update the approval gate for a branch.

    When ``enabled=True`` and ``require_sign_off=True``, Work Order
    execution against this branch is blocked until a human approves the
    Work Order via ``POST /api/work-orders/{id}/approve``.

    The change is recorded as an audit event so governance config changes
    are auditable (VAL-GOV-014).
    """
    gate = await _get_gate_by_branch(session, branch)
    old_values: dict[str, bool | str] = {}
    if gate is None:
        gate = ApprovalGate(
            branch=branch,
            enabled=payload.enabled,
            require_sign_off=payload.require_sign_off,
            updated_by=payload.updated_by,
        )
        session.add(gate)
    else:
        old_values = {
            "enabled": gate.enabled,
            "require_sign_off": gate.require_sign_off,
            "updated_by": gate.updated_by,
        }
        gate.enabled = payload.enabled
        gate.require_sign_off = payload.require_sign_off
        gate.updated_by = payload.updated_by
        gate.updated_at = datetime.now(UTC)
    await session.flush()

    # Audit event for the config change (VAL-GOV-014).
    await log_event(
        session,
        entity_type="approval_gate",
        entity_id=gate.id,
        action=ACTION_GATE_CONFIG_UPDATED,
        actor=payload.updated_by,
        metadata={
            "branch": branch,
            "enabled": payload.enabled,
            "require_sign_off": payload.require_sign_off,
            "old_values": old_values,
        },
    )
    await session.commit()
    await session.refresh(gate)
    return gate
