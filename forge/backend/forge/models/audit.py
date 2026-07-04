"""AuditEvent ORM model — maps to the append-only ``audit_events`` table.

The ``audit_events`` table is append-only at the database level: the
``forge_app`` role has SELECT + INSERT but UPDATE/DELETE are revoked (see
``docker/postgres/init.sql`` and VAL-REQ-028). The ORM model is therefore
read+insert only by design — no update/delete methods are exposed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
        server_default=text("nextval('audit_events_id_seq')"),
    )
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    entity_id: Mapped[Any] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    # `metadata` is reserved by SQLAlchemy Declarative, so the Python
    # attribute is `meta` mapped to the DB column `metadata`.
    meta: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
