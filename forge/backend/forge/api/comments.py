"""Comments API — threaded comments on any knowledge-graph node (M7).

Endpoints:
- POST   /api/comments                — create a comment (or reply)
- GET    /api/comments                — list comments (filter by entity_type/entity_id)
- GET    /api/comments/{id}           — retrieve a single comment with replies
- PATCH  /api/comments/{id}           — update body or metadata
- DELETE /api/comments/{id}           — delete a comment (cascades to replies)

Comments are canonical in Forge Postgres so they persist across Yjs
document restarts and are visible to any user who opens the node
(VAL-COLLAB-006). Threading is implemented via the self-referential
``parent_comment_id`` column (VAL-COLLAB-011).

Comment mutations emit audit events anchored to the parent Forge entity
(entity_type/entity_id), so the existing audit dashboard surfaces
comment activity alongside other state transitions.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import ENTITY_FEATURE_NODE, ENTITY_REQUIREMENT, ENTITY_WORK_ORDER, log_event
from forge.db import get_session
from forge.models.comment import Comment

from .comment_schemas import (
    VALID_COMMENT_ENTITY_TYPES,
    CommentCreate,
    CommentOut,
    CommentUpdate,
)

router = APIRouter(prefix="/api/comments", tags=["comments"])

# Map entity_type string -> forge.audit constant for audit event anchoring.
_AUDIT_ENTITY_MAP = {
    "requirement": ENTITY_REQUIREMENT,
    "feature_node": ENTITY_FEATURE_NODE,
    "work_order": ENTITY_WORK_ORDER,
}


def _validate_entity_type(entity_type: str) -> str:
    if entity_type not in VALID_COMMENT_ENTITY_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"entity_type must be one of {sorted(VALID_COMMENT_ENTITY_TYPES)}, "
                f"got '{entity_type}'"
            ),
        )
    return entity_type


async def _get_comment_or_404(
    session: AsyncSession, comment_id: UUID
) -> Comment:
    c = await session.get(Comment, comment_id)
    if c is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"comment {comment_id} not found",
        )
    return c


def _to_out(c: Comment, replies: list[CommentOut] | None = None) -> CommentOut:
    return CommentOut(
        id=c.id,
        entity_type=c.entity_type,
        entity_id=c.entity_id,
        parent_comment_id=c.parent_comment_id,
        author=c.author,
        body=c.body,
        metadata=c.meta,
        created_at=c.created_at,
        updated_at=c.updated_at,
        replies=replies if replies is not None else [],
    )


def _build_thread(
    comments: list[Comment],
) -> list[CommentOut]:
    """Build a threaded CommentOut tree from a flat list of comments.

    Top-level comments (parent_comment_id is None) become roots; replies
    are nested under their parents. Sorting is by created_at ascending
    so the thread reads chronologically.
    """
    by_id: dict[UUID, CommentOut] = {}
    for c in comments:
        by_id[c.id] = _to_out(c, replies=[])

    roots: list[CommentOut] = []
    for c in comments:
        out = by_id[c.id]
        if c.parent_comment_id is None:
            roots.append(out)
        else:
            parent = by_id.get(c.parent_comment_id)
            if parent is None:
                # Orphan reply (parent deleted via cascade shouldn't
                # happen, but guard anyway) — treat as a root.
                roots.append(out)
            else:
                parent.replies.append(out)

    # Sort roots and each reply list chronologically.
    def _sort_recursive(items: list[CommentOut]) -> list[CommentOut]:
        items.sort(key=lambda x: x.created_at)
        for item in items:
            _sort_recursive(item.replies)
        return items

    return _sort_recursive(roots)


# ---------------------------------------------------------------------------
# POST /api/comments
# ---------------------------------------------------------------------------


@router.post(
    "",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_comment(
    payload: CommentCreate,
    session: AsyncSession = Depends(get_session),
) -> CommentOut:
    """Create a comment or threaded reply (VAL-COLLAB-005/011).

    If ``parent_comment_id`` is provided, it must reference an existing
    comment with the same ``entity_type`` and ``entity_id`` (replies
    cannot cross anchor boundaries). The reply is appended to the
    parent's thread.
    """
    _validate_entity_type(payload.entity_type)

    if payload.parent_comment_id is not None:
        parent = await session.get(Comment, payload.parent_comment_id)
        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    f"parent comment {payload.parent_comment_id} not found; "
                    "cannot create a reply to a non-existent comment."
                ),
            )
        if parent.entity_type != payload.entity_type or parent.entity_id != payload.entity_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    "parent comment belongs to a different entity; "
                    "replies must anchor to the same entity_type/entity_id."
                ),
            )

    c = Comment(
        entity_type=payload.entity_type,
        entity_id=payload.entity_id,
        parent_comment_id=payload.parent_comment_id,
        author=payload.author,
        body=payload.body,
        meta=payload.metadata,
    )
    session.add(c)
    await session.flush()
    # Anchor the audit event to the Forge entity the comment is about,
    # so the audit dashboard surfaces comment activity alongside other
    # state transitions for that entity.
    audit_entity = _AUDIT_ENTITY_MAP[payload.entity_type]
    await log_event(
        session,
        entity_type=audit_entity,
        entity_id=payload.entity_id,
        action="commented",
        actor=payload.author,
        metadata={
            "comment_id": str(c.id),
            "parent_comment_id": str(payload.parent_comment_id)
            if payload.parent_comment_id
            else None,
            "body_preview": payload.body[:200],
        },
    )
    await session.commit()
    await session.refresh(c)
    return _to_out(c)


# ---------------------------------------------------------------------------
# GET /api/comments?entity_type=...&entity_id=...&threaded=true
# ---------------------------------------------------------------------------


@router.get("", response_model=list[CommentOut])
async def list_comments(
    entity_type: str | None = Query(default=None),
    entity_id: UUID | None = Query(default=None),
    threaded: bool = Query(default=True),
    session: AsyncSession = Depends(get_session),
) -> list[CommentOut]:
    """List comments, optionally filtered by entity (VAL-COLLAB-006).

    By default returns a threaded tree (top-level comments with nested
    replies). Pass ``?threaded=false`` for a flat list ordered by
    ``created_at`` ascending. Filter with ``?entity_type=...&entity_id=...``
    to scope to a single Forge entity.
    """
    stmt = select(Comment).order_by(Comment.created_at.asc())
    if entity_type is not None:
        _validate_entity_type(entity_type)
        stmt = stmt.where(Comment.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(Comment.entity_id == entity_id)

    result = await session.execute(stmt)
    comments = list(result.scalars().all())

    if not threaded:
        return [_to_out(c) for c in comments]
    return _build_thread(comments)


# ---------------------------------------------------------------------------
# GET /api/comments/{id}
# ---------------------------------------------------------------------------


@router.get("/{comment_id}", response_model=CommentOut)
async def get_comment(
    comment_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> CommentOut:
    """Retrieve a single comment with its threaded replies."""
    parent = await _get_comment_or_404(session, comment_id)
    # Fetch the parent + all descendants. We do this with a single query
    # for the parent and one for all comments sharing the same
    # entity_type/entity_id, then build the sub-tree rooted at parent.
    stmt = (
        select(Comment)
        .where(
            Comment.entity_type == parent.entity_type,
            Comment.entity_id == parent.entity_id,
        )
        .order_by(Comment.created_at.asc())
    )
    result = await session.execute(stmt)
    all_comments = list(result.scalars().all())
    tree = _build_thread(all_comments)
    for root in tree:
        if root.id == parent.id:
            return root
        # Search one level deep — get_comment is for a specific id.
        for reply in root.replies:
            if reply.id == parent.id:
                return reply
    # Fallback: no descendants, return the parent alone.
    return _to_out(parent)


# ---------------------------------------------------------------------------
# PATCH /api/comments/{id}
# ---------------------------------------------------------------------------


@router.patch("/{comment_id}", response_model=CommentOut)
async def update_comment(
    comment_id: UUID,
    payload: CommentUpdate,
    session: AsyncSession = Depends(get_session),
) -> CommentOut:
    """Update a comment's body or metadata (immutable: author, anchors)."""
    c = await _get_comment_or_404(session, comment_id)
    if payload.body is not None:
        c.body = payload.body
    if payload.metadata is not None:
        c.meta = payload.metadata
    await session.flush()
    audit_entity = _AUDIT_ENTITY_MAP[c.entity_type]
    await log_event(
        session,
        entity_type=audit_entity,
        entity_id=c.entity_id,
        action="comment_updated",
        actor=payload.actor or c.author,
        metadata={"comment_id": str(c.id)},
    )
    await session.commit()
    await session.refresh(c)
    return _to_out(c)


# ---------------------------------------------------------------------------
# DELETE /api/comments/{id}
# ---------------------------------------------------------------------------


@router.delete("/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    comment_id: UUID,
    actor: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a comment and (via ON DELETE CASCADE) its replies."""
    c = await _get_comment_or_404(session, comment_id)
    audit_entity = _AUDIT_ENTITY_MAP[c.entity_type]
    await log_event(
        session,
        entity_type=audit_entity,
        entity_id=c.entity_id,
        action="comment_deleted",
        actor=actor or c.author,
        metadata={"comment_id": str(c.id), "body_preview": c.body[:200]},
    )
    # Delete the comment and any descendants (cascade set in the FK).
    await session.execute(delete(Comment).where(Comment.id == comment_id))
    await session.commit()
