"""Pydantic v2 request/response schemas for the Comments API (M7).

Comments are anchored to any Forge entity (Requirement, FeatureNode,
WorkOrder) and support threaded replies via ``parent_comment_id``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# Valid entity_type values — must match the comment thread semantics
# described in the M7 validation contract (VAL-COLLAB-005).
VALID_COMMENT_ENTITY_TYPES = frozenset(
    {"requirement", "feature_node", "work_order"}
)


class CommentCreate(BaseModel):
    """POST /api/comments request body.

    ``parent_comment_id`` is omitted (or null) for top-level comments
    and set to the parent comment's UUID for threaded replies
    (VAL-COLLAB-011)."""

    entity_type: str = Field(
        ..., description="One of: requirement, feature_node, work_order."
    )
    entity_id: UUID = Field(..., description="The Forge entity this comment anchors to.")
    author: str = Field(..., min_length=1, description="Author identifier (email or name).")
    body: str = Field(..., min_length=1, description="Comment body (markdown).")
    parent_comment_id: UUID | None = Field(
        default=None,
        description="UUID of the parent comment for threaded replies; null for top-level.",
    )
    metadata: dict[str, Any] | None = Field(
        default=None,
        description="Optional metadata (e.g. resolved flag, anchor position).",
    )


class CommentOut(BaseModel):
    """Response schema for a single comment."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entity_type: str
    entity_id: UUID
    parent_comment_id: UUID | None
    author: str
    body: str
    metadata: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime
    replies: list[CommentOut] = Field(
        default_factory=list,
        description="Threaded replies (populated when requested via ?threaded=true).",
    )


class CommentUpdate(BaseModel):
    """PATCH /api/comments/{id} request body — partial update.

    Only ``body`` and ``metadata`` are mutable; ``author`` and the
    parent anchor are immutable after creation."""

    body: str | None = Field(default=None, min_length=1)
    metadata: dict[str, Any] | None = None
    actor: str | None = Field(
        default=None,
        description="Optional actor for the audit event (defaults to existing author).",
    )


# Resolve the forward declaration so CommentOut.replies is well-typed.
CommentOut.model_rebuild()
