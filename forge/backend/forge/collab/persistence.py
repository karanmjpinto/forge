"""Postgres persistence for Yjs documents (VAL-COLLAB-012).

The y-websocket server stores the full Yjs update binary in the
``yjs_documents`` table. On startup the server loads the stored state
for each document so connected clients recover the full document without
data loss after a server restart. Incremental updates are merged into
the stored state on every write.

This module uses ``y_py`` (the Python binding for Yjs) to merge updates
into the cached YDoc and to derive state vectors efficiently. The
storage layer is intentionally minimal — a single row per document with
the cumulative state and its state vector — so that recovery on restart
is a single SELECT.
"""

from __future__ import annotations

import logging

import y_py as Y
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from forge.config import settings
from forge.models.yjs_document import YjsDocument

logger = logging.getLogger(__name__)


class YjsPersistence:
    """Postgres-backed Yjs document store.

    The persistence layer is single-row-per-document: each row holds the
    cumulative Yjs state (the merged output of every update seen so far)
    and its state vector. On apply, a fresh YDoc is constructed from the
    stored state, the new update is applied, and the row is upserted
    with the new full state + derived vector.
    """

    def __init__(self, engine: AsyncEngine | None = None) -> None:
        self._owns_engine = engine is None
        self._engine: AsyncEngine = engine or create_async_engine(
            settings.database_url, pool_pre_ping=True
        )

    async def load(self, doc_name: str) -> Y.YDoc:
        """Return a YDoc populated with the persisted state for ``doc_name``.

        If no row exists, a fresh empty YDoc is returned. State vectors
        are not used here — the full state is applied to a new YDoc, which
        is the safest recovery path (idempotent re-apply of an update is
        a no-op in Yjs).
        """
        doc = Y.YDoc()
        async with self._engine.connect() as conn:
            row = await conn.execute(
                select(YjsDocument.state).where(YjsDocument.doc_name == doc_name)
            )
            stored = row.first()
        if stored is not None and stored[0]:
            try:
                Y.apply_update(doc, bytes(stored[0]))
            except Exception as exc:  # noqa: BLE001
                # A corrupt state blob would prevent the server from
                # starting — log and start fresh rather than crash.
                logger.warning(
                    "Failed to apply persisted Yjs state for %s: %s — starting fresh",
                    doc_name,
                    exc,
                )
                doc = Y.YDoc()
        return doc

    async def apply_update(self, doc_name: str, update: bytes) -> None:
        """Merge ``update`` into the persisted state for ``doc_name``.

        Loads the current stored state (if any), applies the new update,
        and upserts the row with the merged state and freshly-derived
        state vector. This is idempotent: applying the same update twice
        produces the same stored state.
        """
        doc = await self.load(doc_name)
        try:
            Y.apply_update(doc, update)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Invalid Yjs update for %s dropped: %s", doc_name, exc)
            return
        new_state = Y.encode_state_as_update(doc)
        new_vector = Y.encode_state_vector(doc)
        await self._upsert(doc_name, bytes(new_state), bytes(new_vector))

    async def store_state(self, doc_name: str, state: bytes) -> None:
        """Persist a fresh full-state blob for ``doc_name``.

        Used when the server has an in-memory YDoc and wants to checkpoint
        it (e.g. on a periodic flush). The state vector is derived from
        the state.
        """
        doc = Y.YDoc()
        try:
            Y.apply_update(doc, state)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Invalid Yjs state for %s dropped: %s", doc_name, exc
            )
            return
        vector = bytes(Y.encode_state_vector(doc))
        await self._upsert(doc_name, bytes(state), vector)

    async def _upsert(self, doc_name: str, state: bytes, vector: bytes) -> None:
        stmt = pg_insert(YjsDocument).values(
            doc_name=doc_name,
            state=state,
            state_vector=vector,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[YjsDocument.doc_name],
            set_={
                "state": stmt.excluded.state,
                "state_vector": stmt.excluded.state_vector,
                "updated_at": stmt.excluded.updated_at,
            },
        )
        async with self._engine.begin() as conn:
            await conn.execute(stmt)

    async def close(self) -> None:
        if self._owns_engine:
            await self._engine.dispose()


def make_persistence(engine: AsyncEngine | None = None) -> YjsPersistence:
    """Factory used by the server and tests."""
    return YjsPersistence(engine=engine)


__all__ = ["YjsPersistence", "make_persistence"]
