"""Pydantic v2 schemas for the Work Orders API (M3 — Work Order Generator)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# Valid Work Order statuses — must match the CHECK constraint on the
# work_orders table (see docker/postgres/init.sql).
VALID_WORK_ORDER_STATUSES = frozenset(
    {"pending", "approved", "assigned", "in_progress", "review", "done", "failed"}
)

# Valid status transitions (VAL-WORKORDER-021).
# pending → approved → assigned → in_progress → review → done
# Any non-terminal status may transition to `failed`.
VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"approved", "failed"}),
    "approved": frozenset({"assigned", "failed"}),
    "assigned": frozenset({"in_progress", "failed"}),
    "in_progress": frozenset({"review", "failed"}),
    "review": frozenset({"done", "failed"}),
    "done": frozenset(),  # terminal
    "failed": frozenset(),  # terminal
}


# Work Order statuses that count as "human-approved" for the approval gate
# (VAL-GOV-007). A Work Order in any of these statuses has passed the gate.
APPROVED_STATUSES = frozenset({"approved", "assigned", "in_progress", "review", "done"})


class GenerateRequest(BaseModel):
    """POST /api/work-orders/generate request body."""

    feature_node_id: UUID = Field(
        ..., description="UUID of the approved Feature Node to generate from"
    )
    actor: str = Field(
        default="system",
        min_length=1,
        description="Who triggered the generation (for audit event)",
    )
    repo_path: str | None = Field(
        default=None,
        description="Optional repo path to scope the pgvector file search. "
        "If omitted, all indexed code_chunks are searched.",
    )


class GenerateResponse(BaseModel):
    """Response from the generation endpoint."""

    work_order: WorkOrderOut
    generation_meta: dict[str, Any] = Field(
        default_factory=dict,
        description="Model, usage, latency, langfuse_trace_id, file_search info",
    )
    sync_result: dict[str, Any] = Field(
        default_factory=dict,
        description="Huly mirror sync result (target, synced, huly_id, error). "
        "Empty if sync was not attempted.",
    )


class WorkOrderOut(BaseModel):
    """Response schema for a single Work Order."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    feature_node_id: UUID
    title: str
    implementation_plan: str
    acceptance_criteria: list[str] | None = None
    files_to_touch: list[str] | None = None
    status: str
    assigned_agent_run_id: UUID | None = None
    created_at: datetime


class WorkOrderListItem(BaseModel):
    """Compact item for list responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    feature_node_id: UUID
    title: str
    status: str
    created_at: datetime


class StatusUpdateRequest(BaseModel):
    """PATCH /api/work-orders/{id}/status request body."""

    status: str = Field(..., description="New status")
    actor: str = Field(default="system", min_length=1, description="Who made the change")


class ApproveRequest(BaseModel):
    """POST /api/work-orders/{id}/approve request body (M6 — VAL-GOV-007)."""

    actor: str = Field(
        ...,
        min_length=1,
        description="Who approved the Work Order (human email for audit).",
    )
    branch: str = Field(
        default="main",
        description="Branch the approval applies to (must match an approval gate).",
    )
    comment: str | None = Field(
        default=None,
        description="Optional approval comment recorded in the audit event.",
    )
