"""Requirements (PRD) routes. CRUD implemented in M1."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/requirements", tags=["requirements"])
