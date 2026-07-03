"""Validation Result routes. Implemented in M5 (Validator/Feedback Loop)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/validation-results", tags=["validation-results"])
