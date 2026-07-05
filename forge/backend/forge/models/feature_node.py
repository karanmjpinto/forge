"""FeatureNode ORM model — maps to the ``feature_nodes`` table.

Feature Nodes form a hierarchical tree (parent-child) linked to a parent
Requirement (PRD). They are produced by the Blueprint Engine (M2) via
LlamaIndex + Ollama extraction, reviewed by a human via a LangGraph
interrupt() approval gate, and persisted in Forge Postgres.

Status lifecycle:
    proposed → approved → in_progress → done
    proposed → rejected  (re-generation creates new nodes; rejected ones
                           are preserved, never overwritten)

When a parent is rejected, its descendants are also marked rejected
(VAL-BLUEPRINT-014) — ``parent_id`` references are always preserved.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, String, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class FeatureNode(Base):
    __tablename__ = "feature_nodes"

    id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    parent_id: Mapped[UUID | None] = mapped_column(
        PgUUID(as_uuid=True), nullable=True
    )
    requirement_id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    architectural_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    dependencies: Mapped[list[UUID] | None] = mapped_column(
        ARRAY(PgUUID(as_uuid=True)), nullable=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False, default="proposed")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    approved_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
