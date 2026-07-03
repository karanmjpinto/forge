"""Feature Node routes. Implemented in M2 (Blueprint Engine)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/feature-nodes", tags=["feature-nodes"])
