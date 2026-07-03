"""Audit event routes. Implemented in M1/M6 (append-only audit log)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/audit", tags=["audit"])
