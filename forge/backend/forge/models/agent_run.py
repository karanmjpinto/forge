"""AgentRun ORM model — maps to the ``agent_runs`` table.

An Agent Run is the execution of a Work Order through the LangGraph
supervisor/worker/reviewer pipeline. The first node in the graph is always
``gitleaks_preflight`` (NFR4 / VAL-EXEC-002): before OpenHands touches any
code, Gitleaks scans the target repo for secrets.

Status lifecycle:
    pending → running → success | failed
    pending → blocked  (gitleaks pre-flight detected secrets)

When ``gitleaks_status='fail'`` the run is ``blocked``: no worker or reviewer
node is invoked, a security Work Order is automatically created
(VAL-EXEC-003 / VAL-CROSS-015), and an audit event with ``action='blocked'``
is recorded (VAL-GOV-016).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import DateTime, Integer, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    work_order_id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), nullable=False
    )
    orchestrator_model: Mapped[str] = mapped_column(String, nullable=False)
    worker_model: Mapped[str] = mapped_column(String, nullable=False)
    reviewer_model: Mapped[str] = mapped_column(String, nullable=False)
    diff: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String, nullable=False, default="pending"
    )  # pending, running, success, failed, blocked
    cost: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 4), nullable=True
    )
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    temporal_workflow_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    gitleaks_status: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # pass, fail, not_run
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # M6 governance: commit hash for reverse trace (VAL-GOV-003, VAL-CROSS-023).
    # Populated when the agent run's diff is merged into the target repo.
    commit_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    merged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    merged_by: Mapped[str | None] = mapped_column(Text, nullable=True)
