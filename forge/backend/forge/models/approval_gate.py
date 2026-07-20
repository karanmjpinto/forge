"""ApprovalGate ORM model — maps to the ``approval_gates`` table (M6).

Approval gates configure whether a Work Order requires human sign-off
before it can execute against a protected branch (e.g. ``main``).
When a gate is enabled for a branch and ``require_sign_off=True``, the
execute endpoint blocks the run until a human approves the Work Order
via ``POST /api/work-orders/{id}/approve`` (VAL-GOV-007).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class ApprovalGate(Base):
    __tablename__ = "approval_gates"

    id: Mapped[UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    branch: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    require_sign_off: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    updated_by: Mapped[str] = mapped_column(String, nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
