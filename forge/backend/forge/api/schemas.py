"""Pydantic v2 request/response schemas for the Requirements API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

# Valid status values — must match the CHECK constraint on the
# requirements table (see docker/postgres/init.sql).
VALID_STATUSES = frozenset({"draft", "approved", "archived"})


class StructuredFields(BaseModel):
    """Structured PRD fields stored as JSONB.

    All fields optional — a PRD may omit any subset. Stored as the
    ``structured_fields`` JSONB column on the requirements table.
    """

    model_config = ConfigDict(extra="allow")

    goals: list[str] | None = None
    non_goals: list[str] | None = None
    success_metrics: list[str] | None = None
    constraints: list[str] | None = None


class RequirementCreate(BaseModel):
    """POST /api/requirements request body."""

    title: str = Field(..., min_length=1, description="PRD title (required, non-empty)")
    content: str = Field(..., min_length=1, description="Markdown PRD body (required, non-empty)")
    author: str = Field(..., min_length=1, description="Author identifier (email or name)")
    structured_fields: StructuredFields | dict[str, Any] | None = Field(
        default=None, description="Optional structured fields (goals, non_goals, etc.)"
    )


class RequirementUpdate(BaseModel):
    """PUT /api/requirements/:id request body — partial update.

    Any field that is omitted retains its existing value (VAL-REQ-017).
    ``status`` may be set to draft/approved/archived (VAL-REQ-021,
    VAL-REQ-024 restore). ``actor`` is recorded on the audit event only
    and is not persisted on the requirement row.
    """

    title: str | None = Field(default=None, min_length=1)
    content: str | None = Field(default=None, min_length=1)
    structured_fields: StructuredFields | dict[str, Any] | None = None
    status: str | None = None
    author: str | None = Field(default=None, min_length=1)
    actor: str | None = Field(
        default=None,
        description="Optional actor for the audit event (defaults to existing author)",
    )

    @field_validator("status")
    @classmethod
    def _validate_status(cls, v: str | None) -> str | None:
        if v is not None and v not in VALID_STATUSES:
            raise ValueError(
                f"status must be one of {sorted(VALID_STATUSES)}, got '{v}'"
            )
        return v


class RequirementOut(BaseModel):
    """Response schema for a single Requirement."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    content: str
    structured_fields: dict[str, Any] | None
    version: int
    status: str
    author: str
    created_at: datetime
    updated_at: datetime


class RequirementListItem(BaseModel):
    """Compact item for list responses (full entity is returned — superset)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    status: str
    author: str
    created_at: datetime
    updated_at: datetime


class ErrorOut(BaseModel):
    """Standard error envelope."""

    detail: str | dict[str, Any]
