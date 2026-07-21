"""Yjs document persistence model — maps to the ``yjs_documents`` table.

Each row holds the full binary Yjs update for a named document
(``doc_name``). The y-websocket server loads the stored update on
startup and writes incremental updates as they arrive, so document state
survives a server restart (VAL-COLLAB-012). State vectors are also
stored to support efficient sync-step-1 responses.

The table is created by the idempotent migration in
:mod:`forge.db_migrations` (M7).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, LargeBinary, String, func
from sqlalchemy.orm import Mapped, mapped_column

from forge.models.base import Base


class YjsDocument(Base):
    __tablename__ = "yjs_documents"

    # Stable, human-readable document name used as the WebSocket room id.
    # Examples: ``requirement:<uuid>``, ``feature_node:<uuid>``,
    # ``work_order:<uuid>``. Unique per document.
    doc_name: Mapped[str] = mapped_column(
        String(255), primary_key=True, nullable=False
    )
    # Cumulative Yjs update binary (output of Y.update_state). New updates
    # are merged into this blob so it always represents the full document
    # state (idempotent re-apply from any client produces the same value).
    state: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    # State vector binary (output of Y.encode_state_vector). Used by the
    # server to respond to sync-step-1 requests without re-deriving the
    # vector from the full state on every connection.
    state_vector: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, default=b""
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
