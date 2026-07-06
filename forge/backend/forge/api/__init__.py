"""Forge API — FastAPI application entry point.

M0 provides the app skeleton with a health check, CORS, and stub routers.
M1+ workers flesh out the CRUD routes for each knowledge-graph entity.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from forge.config import settings

from .agent_runs import router as agent_runs_router
from .audit import router as audit_router
from .feature_nodes import router as feature_nodes_router
from .indexing import router as indexing_router
from .requirements import router as requirements_router
from .task_tracking import router as task_tracking_router
from .validation import router as validation_router
from .work_orders import router as work_orders_router

app = FastAPI(
    title="Forge API",
    version="0.1.0",
    description="AI-native software factory — knowledge graph & pipeline API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    """Liveness probe used by services.yaml and the docker healthcheck."""
    return {"status": "ok"}


app.include_router(requirements_router)
app.include_router(feature_nodes_router)
app.include_router(work_orders_router)
app.include_router(agent_runs_router)
app.include_router(validation_router)
app.include_router(audit_router)
app.include_router(task_tracking_router)
app.include_router(indexing_router)
