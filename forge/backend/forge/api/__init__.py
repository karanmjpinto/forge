"""Forge API — FastAPI application entry point.

M0 provides the app skeleton with a health check, CORS, and stub routers.
M1+ workers flesh out the CRUD routes for each knowledge-graph entity.

M6 governance additions:
- OpenTelemetry middleware (VAL-GOV-010) — root span per request, trace ID
  in X-Forge-Trace-Id response header.
- Startup migration runner — applies idempotent schema additions
  (commit_hash columns, approval_gates table, audit metadata indexes).
- Trace query router (/api/trace/*) — full lineage + reverse trace.
- Settings router (/api/settings/approval-gates) — configurable gates.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from forge.config import settings
from forge.db_migrations import run_migrations
from forge.observability import configure_otel
from forge.observability.middleware import install_otel_middleware

from .agent_runs import router as agent_runs_router
from .approval_gates import router as approval_gates_router
from .audit import router as audit_router
from .benchmark import router as benchmark_router
from .comments import router as comments_router
from .feature_nodes import router as feature_nodes_router
from .indexing import router as indexing_router
from .requirements import router as requirements_router
from .task_tracking import router as task_tracking_router
from .trace import router as trace_router
from .validation import router as validation_router
from .work_orders import router as work_orders_router

# Configure OpenTelemetry at import time so the tracer provider is ready
# before any request is served (including TestClient requests, which do
# not trigger the lifespan startup event). The lifespan call below is
# redundant but harmless — configure_otel is idempotent.
configure_otel()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown lifecycle.

    On startup:
    - Configure OpenTelemetry (VAL-GOV-010).
    - Run idempotent schema migrations (adds M6 columns/tables to an
      already-running Forge Postgres without a destructive recreate).
    """
    configure_otel()
    try:
        await run_migrations()
    except Exception as exc:  # noqa: BLE001
        # Migrations are best-effort — if the DB is unreachable, the
        # health check will fail and the manifest healthcheck will surface
        # the issue. Don't crash the app on migration errors.
        import logging

        logging.getLogger(__name__).warning(
            "Schema migrations skipped: %s", exc
        )
    yield


app = FastAPI(
    title="Forge API",
    version="0.1.0",
    description="AI-native software factory — knowledge graph & pipeline API.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# OpenTelemetry middleware (VAL-GOV-010) — must be added AFTER CORS so
# the trace span wraps the CORS-handled request.
install_otel_middleware(app)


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
app.include_router(trace_router)
app.include_router(approval_gates_router)
app.include_router(comments_router)
app.include_router(benchmark_router)
