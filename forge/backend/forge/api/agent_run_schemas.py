"""Pydantic v2 schemas for the Agent Runs API (M4 — Multi-Agent Execution)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AgentRunOut(BaseModel):
    """Response schema for a single Agent Run."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    work_order_id: UUID
    orchestrator_model: str
    worker_model: str
    reviewer_model: str
    diff: str | None = None
    status: str
    cost: Decimal | None = None
    duration_seconds: int | None = None
    temporal_workflow_id: str | None = None
    gitleaks_status: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class AgentRunListItem(BaseModel):
    """Compact item for list responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    work_order_id: UUID
    status: str
    gitleaks_status: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class ExecuteRequest(BaseModel):
    """POST /api/work-orders/{id}/execute request body."""

    repo_path: str = Field(
        ...,
        description="Absolute path to the target repository to scan and execute against.",
    )
    actor: str = Field(
        default="system",
        min_length=1,
        description="Who triggered the execution (for audit events).",
    )


class ExecuteResponse(BaseModel):
    """Response from the execute endpoint."""

    agent_run: AgentRunOut
    gitleaks_result: dict[str, Any] | None = Field(
        default=None,
        description="Gitleaks pre-flight scan result (if available).",
    )
    security_work_order_id: UUID | None = Field(
        default=None,
        description=(
            "If gitleaks blocked execution, the ID of the security Work Order "
            "created for remediation."
        ),
    )
