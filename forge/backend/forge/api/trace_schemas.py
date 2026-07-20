"""Pydantic v2 schemas for the Trace API (M6 — Governance & Audit).

Trace responses represent the knowledge-graph lineage between
Requirement, FeatureNode, WorkOrder, AgentRun, and ValidationResult
entities, plus the audit events associated with each hop
(VAL-GOV-001, VAL-GOV-002, VAL-CROSS-023, VAL-CROSS-025).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RequirementTraceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    content: str
    status: str
    version: int
    author: str
    created_at: datetime
    updated_at: datetime


class FeatureNodeTraceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    requirement_id: UUID
    parent_id: UUID | None = None
    name: str
    description: str
    status: str
    approved_by: str | None = None
    approved_at: datetime | None = None
    created_at: datetime


class WorkOrderTraceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    feature_node_id: UUID
    title: str
    status: str
    created_at: datetime


class AgentRunTraceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    work_order_id: UUID
    status: str
    gitleaks_status: str | None = None
    cost: float | None = None
    duration_seconds: int | None = None
    temporal_workflow_id: str | None = None
    diff: str | None = None
    commit_hash: str | None = None
    merged_at: datetime | None = None
    merged_by: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class ValidationResultTraceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    agent_run_id: UUID
    status: str
    follow_up_work_order_id: UUID | None = None
    test_results: dict[str, Any] | None = None
    sast_results: dict[str, Any] | None = None
    qa_findings: dict[str, Any] | None = None
    created_at: datetime


class AuditEventTraceOut(BaseModel):
    """Compact audit event for trace responses (VAL-CROSS-025)."""
    id: int
    entity_type: str
    entity_id: UUID
    action: str
    actor: str
    metadata: dict[str, Any] | None = Field(
        default=None, validation_alias="meta"
    )
    created_at: datetime


class TraceHopAuditEvents(BaseModel):
    """Audit events associated with a single entity in the trace chain."""
    entity_type: str
    entity_id: UUID
    events: list[AuditEventTraceOut] = Field(default_factory=list)


class TraceResponse(BaseModel):
    """Full trace response — the lineage + audit events per hop.

    Used by:
    - GET /api/trace/from-requirement/{id} (VAL-GOV-002)
    - GET /api/trace/from-agent-run/{id} (VAL-GOV-001, VAL-CROSS-007)
    - GET /api/trace?commit_hash=... (VAL-GOV-003, VAL-CROSS-023)
    """
    requirement: RequirementTraceOut
    feature_nodes: list[FeatureNodeTraceOut] = Field(default_factory=list)
    work_orders: list[WorkOrderTraceOut] = Field(default_factory=list)
    agent_runs: list[AgentRunTraceOut] = Field(default_factory=list)
    validation_results: list[ValidationResultTraceOut] = Field(default_factory=list)
    audit_events: list[TraceHopAuditEvents] = Field(default_factory=list)
    # The originating commit hash (if the trace was keyed on a commit)
    commit_hash: str | None = None
    # The originating agent run ID (if the trace was keyed on an agent run)
    agent_run_id: UUID | None = None
    # The originating requirement ID
    requirement_id: UUID | None = None


class ReverseTraceResponse(BaseModel):
    """Reverse trace: commit hash → full chain (VAL-GOV-003, VAL-CROSS-023)."""
    commit_hash: str
    agent_run_id: UUID
    work_order_id: UUID
    feature_node_id: UUID
    requirement_id: UUID
    requirement_title: str
    trace: TraceResponse


class OtelSpanOut(BaseModel):
    """A single OpenTelemetry span (VAL-GOV-010)."""
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    name: str
    start_time_unix_nano: int
    end_time_unix_nano: int
    status: str
    attributes: dict[str, Any] = Field(default_factory=dict)
    resource: dict[str, Any] = Field(default_factory=dict)


class OtelTraceOut(BaseModel):
    """All spans for an OTel trace ID (VAL-GOV-010)."""
    trace_id: str
    spans: list[OtelSpanOut] = Field(default_factory=list)
