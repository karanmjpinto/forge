"""Comment ORM model — threaded comments on any knowledge-graph node.

The ``comments`` table stores threaded discussions anchored to a Forge
entity (Requirement, FeatureNode, WorkOrder). Threading is implemented
via the self-referential ``parent_comment_id`` column: a top-level
comment has ``parent_comment_id = NULL``; a reply points at its parent.
There is no depth limit (replies can be nested arbitrarily), satisfying
VAL-COLLAB-011 (comment threads support threaded replies).

The table is created by the idempotent migration in
:mod:`forge.db_migrations` (M7). Comments are canonical in Forge
Postgres so they persist across Yjs document restarts and are visible to
any user who opens the node (VAL-COLLAB-006).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class Comment(Base):
    __tablename__ = "comments"

    id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    # The Forge entity this comment thread is anchored to. ``entity_type``
    # is one of: requirement, feature_node, work_order.
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), nullable=False
    )
    # Self-reference for threaded replies. NULL for top-level comments.
    parent_comment_id: Mapped[UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("comments.id", ondelete="CASCADE"),
        nullable=True,
    )
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # Optional metadata (e.g. resolved flag, anchor position in the
    # document for inline comments). Reserved for future use.
    meta: Mapped[dict[str, Any] | None] = mapped_column(
        "metadata", JSONB, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
