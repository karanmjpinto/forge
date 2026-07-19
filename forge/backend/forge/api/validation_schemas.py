"""Pydantic v2 schemas for the Validation Results API (M5)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ValidationResultOut(BaseModel):
    """Response schema for a single Validation Result."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_run_id: UUID
    test_results: dict[str, Any] | None = None
    sast_results: dict[str, Any] | None = None
    qa_findings: dict[str, Any] | None = None
    status: str
    follow_up_work_order_id: UUID | None = None
    created_at: datetime


class ValidationResultListItem(BaseModel):
    """Compact item for list responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_run_id: UUID
    status: str
    follow_up_work_order_id: UUID | None = None
    created_at: datetime


class TriggerValidationRequest(BaseModel):
    """POST /api/validation-results/trigger request body."""

    agent_run_id: UUID = Field(
        ..., description="UUID of the agent run to validate"
    )
    repo_path: str = Field(
        ..., description="Absolute path to the target repository"
    )
    actor: str = Field(
        default="system",
        min_length=1,
        description="Who triggered the validation (for audit events)",
    )
    is_web_app: bool = Field(
        default=False,
        description="Whether the Work Order target is a web app (enables Playwright QA)",
    )
    feedback_depth: int = Field(
        default=0,
        ge=0,
        description="Current feedback loop depth (0 = initial validation)",
    )


class TriggerValidationResponse(BaseModel):
    """Response from the trigger endpoint."""

    validation_result: ValidationResultOut
    follow_up_work_order_id: UUID | None = None
    escalated: bool = Field(
        default=False,
        description="True if max feedback depth exceeded and escalated to human",
    )
