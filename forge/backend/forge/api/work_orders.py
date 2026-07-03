"""Work Order routes. Implemented in M3 (Work Order Generator)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/work-orders", tags=["work-orders"])
