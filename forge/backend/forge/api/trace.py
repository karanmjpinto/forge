"""Trace query API — M6 Governance & Audit Layer.

Endpoints:
- GET /api/trace/from-requirement/{requirement_id}
    Full chain: Requirement → FeatureNodes → WorkOrders → AgentRuns →
    ValidationResults + audit events per hop (VAL-GOV-002, VAL-CROSS-025).
- GET /api/trace/from-agent-run/{agent_run_id}
    Reverse: AgentRun → WorkOrder → FeatureNode → Requirement
    (VAL-GOV-001, VAL-CROSS-007).
- GET /api/trace?commit_hash={hash}
    Reverse trace by commit hash: commit → AgentRun → WorkOrder →
    FeatureNode → Requirement (VAL-GOV-003, VAL-CROSS-023).
    Returns 404 for unknown commit (VAL-CROSS-024).
- GET /api/trace/otel/{trace_id}
    OpenTelemetry spans for a trace ID (VAL-GOV-010).

All trace endpoints are READ-ONLY. There is no PUT/PATCH/DELETE on
audit_events or trace endpoints (VAL-CROSS-027, VAL-GOV-004).
The trace query is optimized to complete in < 1s for a moderate graph
(VAL-GOV-020, VAL-CROSS-026) using a bounded set of indexed SELECTs
rather than recursive graph walks.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.db import get_session
from forge.models.agent_run import AgentRun
from forge.models.audit import AuditEvent
from forge.models.feature_node import FeatureNode
from forge.models.requirement import Requirement
from forge.models.validation_result import ValidationResult
from forge.models.work_order import WorkOrder
from forge.observability import get_span_recorder

from .trace_schemas import (
    AgentRunTraceOut,
    AuditEventTraceOut,
    FeatureNodeTraceOut,
    OtelSpanOut,
    OtelTraceOut,
    RequirementTraceOut,
    TraceHopAuditEvents,
    TraceResponse,
    ValidationResultTraceOut,
    WorkOrderTraceOut,
)

router = APIRouter(prefix="/api/trace", tags=["trace"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _build_trace_from_requirement(
    session: AsyncSession, requirement: Requirement
) -> TraceResponse:
    """Build a full trace response starting from a Requirement.

    Uses bounded, indexed SELECTs (not recursive graph walks) so the
    query completes in < 1s for a moderate graph (VAL-GOV-020).
    """
    req_out = RequirementTraceOut.model_validate(requirement)

    # Feature nodes for this requirement
    fn_result = await session.execute(
        select(FeatureNode)
        .where(FeatureNode.requirement_id == requirement.id)
        .order_by(FeatureNode.created_at)
    )
    feature_nodes = list(fn_result.scalars().all())
    fn_ids = [fn.id for fn in feature_nodes]

    # Work orders for these feature nodes
    work_orders: list[WorkOrder] = []
    wo_ids: list[UUID] = []
    if fn_ids:
        wo_result = await session.execute(
            select(WorkOrder)
            .where(WorkOrder.feature_node_id.in_(fn_ids))
            .order_by(WorkOrder.created_at)
        )
        work_orders = list(wo_result.scalars().all())
        wo_ids = [wo.id for wo in work_orders]

    # Agent runs for these work orders
    agent_runs: list[AgentRun] = []
    ar_ids: list[UUID] = []
    if wo_ids:
        ar_result = await session.execute(
            select(AgentRun)
            .where(AgentRun.work_order_id.in_(wo_ids))
            .order_by(AgentRun.started_at.nullslast())
        )
        agent_runs = list(ar_result.scalars().all())
        ar_ids = [ar.id for ar in agent_runs]

    # Validation results for these agent runs
    validation_results: list[ValidationResult] = []
    if ar_ids:
        vr_result = await session.execute(
            select(ValidationResult)
            .where(ValidationResult.agent_run_id.in_(ar_ids))
            .order_by(ValidationResult.created_at)
        )
        validation_results = list(vr_result.scalars().all())

    # Audit events for the requirement itself + all descendants.
    # Single query against the (entity_type, entity_id) index + the GIN
    # metadata index keeps this fast (VAL-GOV-020).
    entity_ids = [requirement.id, *fn_ids, *wo_ids, *ar_ids]
    audit_by_entity: dict[tuple[str, UUID], list[AuditEvent]] = {}
    if entity_ids:
        # Query per entity_type to leverage the (entity_type, entity_id) index.
        for etype, eid_list in (
            ("requirement", [requirement.id]),
            ("feature_node", fn_ids),
            ("work_order", wo_ids),
            ("agent_run", ar_ids),
        ):
            if not eid_list:
                continue
            ev_result = await session.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.entity_type == etype,
                    AuditEvent.entity_id.in_(eid_list),
                )
                .order_by(AuditEvent.created_at, AuditEvent.id)
            )
            for ev in ev_result.scalars().all():
                audit_by_entity.setdefault((etype, ev.entity_id), []).append(ev)
        # Validation result audit events
        vr_ids = [vr.id for vr in validation_results]
        if vr_ids:
            ev_result = await session.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.entity_type == "validation_result",
                    AuditEvent.entity_id.in_(vr_ids),
                )
                .order_by(AuditEvent.created_at, AuditEvent.id)
            )
            for ev in ev_result.scalars().all():
                audit_by_entity.setdefault(
                    ("validation_result", ev.entity_id), []
                ).append(ev)

    # Assemble audit hops
    audit_hops: list[TraceHopAuditEvents] = []
    audit_hops.append(
        TraceHopAuditEvents(
            entity_type="requirement",
            entity_id=requirement.id,
            events=[
                AuditEventTraceOut.model_validate(ev, from_attributes=True)
                for ev in audit_by_entity.get(("requirement", requirement.id), [])
            ],
        )
    )
    for fn in feature_nodes:
        audit_hops.append(
            TraceHopAuditEvents(
                entity_type="feature_node",
                entity_id=fn.id,
                events=[
                    AuditEventTraceOut.model_validate(ev, from_attributes=True)
                    for ev in audit_by_entity.get(("feature_node", fn.id), [])
                ],
            )
        )
    for wo in work_orders:
        audit_hops.append(
            TraceHopAuditEvents(
                entity_type="work_order",
                entity_id=wo.id,
                events=[
                    AuditEventTraceOut.model_validate(ev, from_attributes=True)
                    for ev in audit_by_entity.get(("work_order", wo.id), [])
                ],
            )
        )
    for ar in agent_runs:
        audit_hops.append(
            TraceHopAuditEvents(
                entity_type="agent_run",
                entity_id=ar.id,
                events=[
                    AuditEventTraceOut.model_validate(ev, from_attributes=True)
                    for ev in audit_by_entity.get(("agent_run", ar.id), [])
                ],
            )
        )
    for vr in validation_results:
        audit_hops.append(
            TraceHopAuditEvents(
                entity_type="validation_result",
                entity_id=vr.id,
                events=[
                    AuditEventTraceOut.model_validate(ev, from_attributes=True)
                    for ev in audit_by_entity.get(("validation_result", vr.id), [])
                ],
            )
        )

    return TraceResponse(
        requirement=req_out,
        feature_nodes=[
            FeatureNodeTraceOut.model_validate(fn, from_attributes=True)
            for fn in feature_nodes
        ],
        work_orders=[
            WorkOrderTraceOut.model_validate(wo, from_attributes=True)
            for wo in work_orders
        ],
        agent_runs=[
            AgentRunTraceOut.model_validate(ar, from_attributes=True)
            for ar in agent_runs
        ],
        validation_results=[
            ValidationResultTraceOut.model_validate(vr, from_attributes=True)
            for vr in validation_results
        ],
        audit_events=audit_hops,
        requirement_id=requirement.id,
    )


# ---------------------------------------------------------------------------
# GET /api/trace/from-requirement/{requirement_id}
# ---------------------------------------------------------------------------


@router.get(
    "/from-requirement/{requirement_id}",
    response_model=TraceResponse,
    summary="Full lineage from a Requirement (PRD) to validation results",
)
async def trace_from_requirement(
    requirement_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> TraceResponse:
    """Return the full lineage: Requirement → FeatureNodes → WorkOrders →
    AgentRuns → ValidationResults, plus audit events for each hop
    (VAL-GOV-002, VAL-CROSS-025).

    The query is bounded and indexed so it completes in < 1s for a
    moderate graph (VAL-GOV-020).
    """
    req = await session.get(Requirement, requirement_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"requirement {requirement_id} not found",
        )
    return await _build_trace_from_requirement(session, req)


# ---------------------------------------------------------------------------
# GET /api/trace/from-agent-run/{agent_run_id}
# ---------------------------------------------------------------------------


@router.get(
    "/from-agent-run/{agent_run_id}",
    response_model=TraceResponse,
    summary="Reverse trace: AgentRun → WorkOrder → FeatureNode → Requirement",
)
async def trace_from_agent_run(
    agent_run_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> TraceResponse:
    """Return the full chain from an Agent Run back to the originating
    Requirement (PRD), plus downstream validation results and audit
    events for each hop (VAL-GOV-001, VAL-CROSS-007, VAL-CROSS-025).

    Given any agent run, this answers "which PRD requirement caused this?"
    in a single query.
    """
    ar = await session.get(AgentRun, agent_run_id)
    if ar is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"agent_run {agent_run_id} not found",
        )
    wo = await session.get(WorkOrder, ar.work_order_id)
    if wo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"work_order {ar.work_order_id} not found",
        )
    fn = await session.get(FeatureNode, wo.feature_node_id)
    if fn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature_node {wo.feature_node_id} not found",
        )
    req = await session.get(Requirement, fn.requirement_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"requirement {fn.requirement_id} not found",
        )
    trace = await _build_trace_from_requirement(session, req)
    trace.agent_run_id = ar.id
    trace.commit_hash = ar.commit_hash
    return trace


# ---------------------------------------------------------------------------
# GET /api/trace?commit_hash={hash}
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=TraceResponse,
    summary="Reverse trace by commit hash → full chain",
)
async def trace_by_commit_hash(
    commit_hash: str = Query(
        ..., min_length=7, description="Git commit hash to trace"
    ),
    session: AsyncSession = Depends(get_session),
) -> TraceResponse:
    """Reverse trace: commit hash → AgentRun → WorkOrder → FeatureNode →
    Requirement, plus audit events per hop (VAL-GOV-003, VAL-CROSS-023,
    VAL-CROSS-025).

    Returns 404 for an unknown commit hash (VAL-CROSS-024). The query
    completes in < 2s (VAL-CROSS-026).
    """
    # Look up the agent run by commit_hash. The agent_runs_commit_hash_idx
    # partial index makes this an indexed lookup.
    ar_result = await session.execute(
        select(AgentRun).where(AgentRun.commit_hash == commit_hash).limit(1)
    )
    ar = ar_result.scalar_one_or_none()
    if ar is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No agent run found for commit_hash '{commit_hash}'. "
                "The commit hash must match an agent run whose diff was merged."
            ),
        )
    wo = await session.get(WorkOrder, ar.work_order_id)
    if wo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"work_order {ar.work_order_id} not found",
        )
    fn = await session.get(FeatureNode, wo.feature_node_id)
    if fn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"feature_node {wo.feature_node_id} not found",
        )
    req = await session.get(Requirement, fn.requirement_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"requirement {fn.requirement_id} not found",
        )
    trace = await _build_trace_from_requirement(session, req)
    trace.agent_run_id = ar.id
    trace.commit_hash = ar.commit_hash
    return trace


# ---------------------------------------------------------------------------
# GET /api/trace/otel/{trace_id}  (VAL-GOV-010)
# ---------------------------------------------------------------------------


@router.get(
    "/otel/{trace_id}",
    response_model=OtelTraceOut,
    summary="OpenTelemetry spans for a trace ID (VAL-GOV-010)",
)
async def otel_trace(trace_id: str) -> OtelTraceOut:
    """Return all OTel spans captured for a trace ID.

    In local dev (no OTLP collector), spans are captured by the in-memory
    recorder. In production with an OTLP collector, this endpoint returns
    spans from the recorder if still in memory, otherwise an empty list
    (use Jaeger/Tempo for full historical queries).
    """
    recorder = get_span_recorder()
    if recorder is None:
        return OtelTraceOut(trace_id=trace_id, spans=[])
    spans = recorder.get_spans(trace_id)
    return OtelTraceOut(
        trace_id=trace_id,
        spans=[OtelSpanOut(**s) for s in spans],
    )
