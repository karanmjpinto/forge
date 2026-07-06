"""TaskTracking ORM model — maps to the ``task_tracking`` table.

This table is the Huly fallback: when the full Huly Docker stack cannot run
(RAM constraints on this host), approved Feature Nodes and Work Orders are
mirrored into this table instead of being pushed to the Huly API. Forge
Postgres remains the canonical source of truth; ``task_tracking`` is a
display surface that backs the Next.js TaskBoard component.

When Huly IS available (``FORGE_HULY_ENABLED=true``), the mirror pushes to
the Huly API as epics/tasks and this table is not used.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class TaskTracking(Base):
    __tablename__ = "task_tracking"

    id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    # feature_node | work_order
    entity_id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # epic | task — what this maps to in Huly
    huly_equivalent_field: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Huly-side ID (epic/task ID) when Huly is enabled; null in pure fallback.
    huly_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    # For work_order entries: the Huly epic ID this task is linked to.
    parent_huly_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="todo")
    assignee: Mapped[str | None] = mapped_column(Text, nullable=True)
    comments: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
