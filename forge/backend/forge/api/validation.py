"""Validation Result routes (M5 — Validator/Feedback Loop).

Endpoints:
- GET    /api/validation-results          list results (filter by
  agent_run_id, status)
- GET    /api/validation-results/{id}     retrieve a single result
- POST   /api/validation-results/trigger  manually trigger validation

Validation runs automatically after a successful agent run
(VAL-VALIDATE-016). It is skipped for failed/blocked runs
(VAL-VALIDATE-017).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.validation import (
    run_validation_pipeline,
)
from forge.db import get_session
from forge.models.agent_run import AgentRun
from forge.models.validation_result import ValidationResult
from forge.models.work_order import WorkOrder

from .validation_schemas import (
    TriggerValidationRequest,
    TriggerValidationResponse,
    ValidationResultListItem,
    ValidationResultOut,
)

router = APIRouter(prefix="/api/validation-results", tags=["validation-results"])


# ---------------------------------------------------------------------------
# GET /api/validation-results  (list, filterable)
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[ValidationResultListItem],
    summary="List Validation Results (filterable by agent_run_id and status)",
)
async def list_validation_results(
    agent_run_id: UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    session: AsyncSession = Depends(get_session),
) -> list[ValidationResult]:
    """List all Validation Results, optionally filtered by
    ``agent_run_id`` or ``status``."""
    stmt = select(ValidationResult).order_by(
        ValidationResult.created_at.desc()
    )
    if agent_run_id is not None:
        stmt = stmt.where(ValidationResult.agent_run_id == agent_run_id)
    if status_filter is not None:
        stmt = stmt.where(ValidationResult.status == status_filter)
    result = await session.execute(stmt)
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# GET /api/validation-results/{id}
# ---------------------------------------------------------------------------


@router.get(
    "/{vr_id}",
    response_model=ValidationResultOut,
    summary="Retrieve a single Validation Result with full details",
)
async def get_validation_result(
    vr_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> ValidationResult:
    """Return the full Validation Result detail including ``test_results``,
    ``sast_results``, ``qa_findings``, ``status``, and
    ``follow_up_work_order_id``."""
    vr = await session.get(ValidationResult, vr_id)
    if vr is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"validation_result {vr_id} not found",
        )
    return vr


# ---------------------------------------------------------------------------
# POST /api/validation-results/trigger
# ---------------------------------------------------------------------------


@router.post(
    "/trigger",
    response_model=TriggerValidationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Trigger validation on a completed agent run (M5)",
)
async def trigger_validation(
    payload: TriggerValidationRequest,
    session: AsyncSession = Depends(get_session),
) -> TriggerValidationResponse:
    """Manually trigger the validation pipeline on an agent run.

    The agent run must have ``status='success'`` (VAL-VALIDATE-017:
    validation is skipped for failed/blocked runs).

    The pipeline:
    1. Applies the diff to a clean checkout (VAL-VALIDATE-018)
    2. Runs tests (VAL-VALIDATE-001)
    3. Runs lint + typecheck (VAL-VALIDATE-002)
    4. Runs SAST: Bandit + ESLint security (VAL-VALIDATE-003/004/006)
    5. Runs Playwright QA (VAL-VALIDATE-007/008/028)
    6. Creates follow-up WO on failures (VAL-VALIDATE-009-012)
    """
    agent_run = await session.get(AgentRun, payload.agent_run_id)
    if agent_run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"agent_run {payload.agent_run_id} not found",
        )

    # VAL-VALIDATE-017: skip validation for failed/blocked runs
    if agent_run.status in ("failed", "blocked"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Validation skipped: agent run status is '{agent_run.status}' "
                "(only 'success' runs can be validated)"
            ),
        )

    if agent_run.status != "success":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Agent run status is '{agent_run.status}' — must be 'success' to validate"
            ),
        )

    work_order = await session.get(WorkOrder, agent_run.work_order_id)
    if work_order is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"work_order {agent_run.work_order_id} not found",
        )

    outcome = await run_validation_pipeline(
        session=session,
        agent_run=agent_run,
        work_order=work_order,
        repo_path=payload.repo_path,
        is_web_app=payload.is_web_app,
        feedback_depth=payload.feedback_depth,
    )

    # Fetch the persisted validation result
    from sqlalchemy import select as sa_select

    stmt = (
        sa_select(ValidationResult)
        .where(ValidationResult.agent_run_id == agent_run.id)
        .order_by(ValidationResult.created_at.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    vr = result.scalar_one_or_none()

    if vr is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Validation completed but result was not persisted",
        )

    return TriggerValidationResponse(
        validation_result=ValidationResultOut.model_validate(vr),
        follow_up_work_order_id=outcome.follow_up_work_order_id,
        escalated=outcome.escalated,
    )
