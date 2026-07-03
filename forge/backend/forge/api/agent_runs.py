"""Agent Run routes. Implemented in M4 (Multi-Agent Execution)."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/agent-runs", tags=["agent-runs"])
