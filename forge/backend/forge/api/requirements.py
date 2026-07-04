"""Requirements (PRD) CRUD routes.

Endpoints:
- POST   /api/requirements          — create a requirement (draft, version 1)
- GET    /api/requirements          — list non-archived requirements (paginated)
- GET    /api/requirements/{id}     — retrieve a single requirement (404 if missing)
- PUT    /api/requirements/{id}     — partial update with version increment
- DELETE /api/requirements/{id}     — soft delete (status -> 'archived'), idempotent

Every operation emits an immutable audit event (see forge.audit). The
audit_events table is append-only at the database level (forge_app role has
UPDATE/DELETE revoked), satisfying VAL-REQ-028.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import (
    ACTION_ARCHIVED,
    ACTION_CREATED,
    ACTION_UPDATED,
    ENTITY_REQUIREMENT,
    log_event,
)
from forge.db import get_session
from forge.models.requirement import Requirement

from .schemas import (
    RequirementCreate,
    RequirementListItem,
    RequirementOut,
    RequirementUpdate,
)

router = APIRouter(prefix="/api/requirements", tags=["requirements"])

# Soft-cap on page size to prevent unbounded queries.
MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 20


def _structured_fields_as_dict(
    value: Any,
) -> dict[str, Any] | None:
    """Normalize the structured_fields input to a dict (or None)."""
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    # Pydantic model (StructuredFields) — dump to dict, dropping None fields
    if hasattr(value, "model_dump"):
        dumped = value.model_dump(exclude_none=True)
        return dumped or None
    return None


async def _get_requirement_or_404(
    session: AsyncSession, requirement_id: UUID
) -> Requirement:
    """Fetch a requirement by ID or raise 404."""
    req = await session.get(Requirement, requirement_id)
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"requirement {requirement_id} not found",
        )
    return req


# ---------------------------------------------------------------------------
# POST /api/requirements
# ---------------------------------------------------------------------------


@router.post(
    "",
    response_model=RequirementOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new Requirement (PRD)",
)
async def create_requirement(
    payload: RequirementCreate,
    session: AsyncSession = Depends(get_session),
) -> Requirement:
    """Create a new requirement with status='draft', version=1.

    Emits an audit event with action='created' and metadata containing the
    requirement title.
    """
    sf_dict = _structured_fields_as_dict(payload.structured_fields)
    req = Requirement(
        title=payload.title,
        content=payload.content,
        author=payload.author,
        structured_fields=sf_dict,
        version=1,
        status="draft",
    )
    session.add(req)
    await session.flush()  # populate req.id / created_at / updated_at

    await log_event(
        session,
        entity_type=ENTITY_REQUIREMENT,
        entity_id=req.id,
        action=ACTION_CREATED,
        actor=payload.author,
        metadata={"title": req.title, "status": req.status, "version": req.version},
    )
    await session.commit()
    await session.refresh(req)
    return req


# ---------------------------------------------------------------------------
# GET /api/requirements  (list, paginated, excludes archived)
# ---------------------------------------------------------------------------


@router.get(
    "",
    response_model=list[RequirementListItem],
    summary="List non-archived Requirements (paginated)",
)
async def list_requirements(
    response: Response,
    limit: int = Query(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[Requirement]:
    """Return all non-archived requirements, newest first.

    Pagination metadata is exposed via response headers (``X-Total-Count``,
    ``X-Page-Size``, ``X-Offset``) and a ``Link`` header (prev/next) so the
    response body remains a plain JSON array (VAL-REQ-013/014).
    """
    base_filter = Requirement.status != "archived"

    total = await session.scalar(select(func.count()).select_from(Requirement).where(base_filter))
    total = total or 0

    stmt = (
        select(Requirement)
        .where(base_filter)
        .order_by(Requirement.created_at.desc(), Requirement.id.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    items = list(result.scalars().all())

    # Pagination metadata in headers (body stays a JSON array).
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Page-Size"] = str(limit)
    response.headers["X-Offset"] = str(offset)

    links: list[str] = []
    base = "/api/requirements"
    if offset + limit < total:
        next_offset = offset + limit
        links.append(f'<{base}?limit={limit}&offset={next_offset}>; rel="next"')
    if offset > 0:
        prev_offset = max(0, offset - limit)
        links.append(f'<{base}?limit={limit}&offset={prev_offset}>; rel="prev"')
    if links:
        response.headers["Link"] = ", ".join(links)

    return items


# ---------------------------------------------------------------------------
# GET /api/requirements/{id}
# ---------------------------------------------------------------------------


@router.get(
    "/{requirement_id}",
    response_model=RequirementOut,
    summary="Retrieve a single Requirement",
)
async def get_requirement(
    requirement_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> Requirement:
    """Return the full requirement by UUID (including archived ones)."""
    return await _get_requirement_or_404(session, requirement_id)


# ---------------------------------------------------------------------------
# PUT /api/requirements/{id}  (partial update, version increment)
# ---------------------------------------------------------------------------


@router.put(
    "/{requirement_id}",
    response_model=RequirementOut,
    summary="Update an existing Requirement (partial, version increment)",
)
async def update_requirement(
    requirement_id: UUID,
    payload: RequirementUpdate,
    session: AsyncSession = Depends(get_session),
) -> Requirement:
    """Partially update a requirement.

    Only fields present in the payload are changed; omitted fields retain
    their existing values (VAL-REQ-017). On any change, ``version``
    increments by 1 and ``updated_at`` is refreshed. Emits an audit event
    with action='updated' and metadata containing the field-level diff.
    """
    req = await _get_requirement_or_404(session, requirement_id)

    changes: dict[str, Any] = {}
    if payload.title is not None and payload.title != req.title:
        changes["title"] = {"old": req.title, "new": payload.title}
    if payload.content is not None and payload.content != req.content:
        changes["content"] = {"old": req.content, "new": payload.content}
    if payload.author is not None and payload.author != req.author:
        changes["author"] = {"old": req.author, "new": payload.author}
    if payload.status is not None and payload.status != req.status:
        changes["status"] = {"old": req.status, "new": payload.status}

    sf_dict = _structured_fields_as_dict(payload.structured_fields)
    if sf_dict is not None and sf_dict != (req.structured_fields or {}):
        changes["structured_fields"] = {
            "old": req.structured_fields,
            "new": sf_dict,
        }

    actor = payload.actor or req.author

    if not changes:
        # No-op update: still bump version + updated_at to satisfy
        # VAL-REQ-015 (version increment on PUT).
        changes["_note"] = "no field-level changes"
    else:
        if payload.title is not None:
            req.title = payload.title
        if payload.content is not None:
            req.content = payload.content
        if payload.author is not None:
            req.author = payload.author
        if payload.status is not None:
            req.status = payload.status
        if sf_dict is not None:
            req.structured_fields = sf_dict

    req.version = req.version + 1
    # Force updated_at to now() at the DB level.
    await session.execute(
        update(Requirement)
        .where(Requirement.id == requirement_id)
        .values(updated_at=func.now(), version=req.version)
    )
    await session.flush()
    await session.refresh(req)

    await log_event(
        session,
        entity_type=ENTITY_REQUIREMENT,
        entity_id=req.id,
        action=ACTION_UPDATED,
        actor=actor,
        metadata={
            "title": req.title,
            "version": req.version,
            "changes": changes,
        },
    )
    await session.commit()
    await session.refresh(req)
    return req


# ---------------------------------------------------------------------------
# DELETE /api/requirements/{id}  (soft delete -> archived, idempotent)
# ---------------------------------------------------------------------------


@router.delete(
    "/{requirement_id}",
    status_code=status.HTTP_200_OK,
    summary="Archive (soft delete) a Requirement",
)
async def archive_requirement(
    requirement_id: UUID,
    actor: str | None = Query(default=None, description="Actor for the audit event"),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Soft-delete a requirement by setting status='archived'.

    Idempotent: archiving an already-archived requirement returns 200 with
    no error (VAL-REQ-023). The row is NOT removed from the table. Emits
    an audit event with action='archived' recording the prior status.
    Restorable via PUT with status='draft'/'approved' (VAL-REQ-024).
    """
    req = await _get_requirement_or_404(session, requirement_id)
    prior_status = req.status
    actor = actor or req.author

    if req.status != "archived":
        req.status = "archived"
        await session.execute(
            update(Requirement)
            .where(Requirement.id == requirement_id)
            .values(status="archived")
        )
        await session.flush()
        await session.refresh(req)

    await log_event(
        session,
        entity_type=ENTITY_REQUIREMENT,
        entity_id=req.id,
        action=ACTION_ARCHIVED,
        actor=actor,
        metadata={
            "title": req.title,
            "prior_status": prior_status,
            "version": req.version,
        },
    )
    await session.commit()
    await session.refresh(req)
    return {"id": str(req.id), "status": req.status, "archived": True}
