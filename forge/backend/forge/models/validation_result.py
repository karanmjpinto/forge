"""ValidationResult ORM model — maps to the ``validation_results`` table.

A Validation Result is produced by the M5 Validator after a successful
agent run. The pipeline runs:

1. **Tests** (pytest / vitest) — unit + integration tests on the
   agent-produced code (VAL-VALIDATE-001).
2. **Lint + Typecheck** (ruff / eslint / tsc) — code quality checks
   (VAL-VALIDATE-002).
3. **SAST** — Bandit (Python) + ESLint security (TypeScript).
   Deterministic and **authoritative** over the LLM reviewer
   (VAL-VALIDATE-003, VAL-VALIDATE-004, VAL-VALIDATE-006).
4. **Playwright QA** — browser-based DOM interaction for web apps.
   Skipped gracefully for non-web Work Orders (VAL-VALIDATE-007,
   VAL-VALIDATE-028).

If any check fails, a follow-up Work Order is automatically created,
linked to the same ``feature_node_id`` as the original Work Order
(VAL-VALIDATE-009 through VAL-VALIDATE-012). If all checks pass, no
follow-up is created (VAL-VALIDATE-015).

The feedback loop converges with a maximum depth (default 3) after
which the system escalates to a human instead of creating another
Work Order (VAL-VALIDATE-021).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class ValidationResult(Base):
    __tablename__ = "validation_results"

    id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    agent_run_id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), nullable=False
    )
    test_results: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    sast_results: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    qa_findings: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)  # pass, fail
    follow_up_work_order_id: Mapped[UUID | None] = mapped_column(
        PgUUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
