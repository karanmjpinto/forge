"""Pydantic v2 schemas for the Feature Nodes API (Blueprint Engine)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FeatureNodeOut(BaseModel):
    """Response schema for a single Feature Node."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_id: UUID | None = None
    requirement_id: UUID
    name: str
    description: str
    architectural_notes: str | None = None
    dependencies: list[UUID] | None = None
    status: str
    created_at: datetime
    approved_by: str | None = None
    approved_at: datetime | None = None


class FeatureNodeListItem(BaseModel):
    """Compact item for list responses."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_id: UUID | None = None
    requirement_id: UUID
    name: str
    status: str
    created_at: datetime


class ExtractRequest(BaseModel):
    """POST /api/feature-nodes/extract request body."""

    requirement_id: UUID = Field(..., description="UUID of the approved PRD to extract from")


class ExtractResponse(BaseModel):
    """Response from the extraction endpoint (proposed tree, awaiting approval)."""

    thread_id: str = Field(..., description="LangGraph thread ID for resuming the workflow")
    status: str = Field(..., description="Workflow status: 'proposed' or 'error'")
    proposed_tree: list[dict[str, Any]] = Field(
        default_factory=list, description="Flattened Feature Node specs with temp IDs"
    )
    extraction_meta: dict[str, Any] = Field(
        default_factory=dict, description="Model, usage, latency, langfuse_trace_id"
    )
    error: str | None = None


class ApprovalRequest(BaseModel):
    """POST /api/feature-nodes/approve or /reject request body."""

    thread_id: str = Field(..., description="LangGraph thread ID from the extraction response")
    approver: str = Field(..., min_length=1, description="Approver identity (email or name)")


class ApprovalResponse(BaseModel):
    """Response from the approval/rejection endpoint."""

    status: str
    thread_id: str
    committed_node_ids: list[UUID] | None = None
    rejected_node_ids: list[UUID] | None = None
    sync_results: list[dict[str, str | bool]] | None = None
    error: str | None = None


class FeatureNodeUpdate(BaseModel):
    """PATCH /api/feature-nodes/{id} request body — partial update of
    editable fields (architectural_notes, description, name).

    Used by the M7 collaborative architectural-notes editor to persist
    Yjs-edited content back to the canonical Forge Postgres record.
    All fields are optional; only provided fields are updated. The
    `actor` field is recorded in the audit log.
    """

    name: str | None = None
    description: str | None = None
    architectural_notes: str | None = None
    actor: str = Field(default="collab-user", description="User making the change")
