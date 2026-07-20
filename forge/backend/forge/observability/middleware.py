"""FastAPI middleware for OpenTelemetry cross-system tracing (VAL-GOV-010).

Wraps every incoming HTTP request in an OTel root span and stores the
trace ID in request state so downstream handlers and the trace query
endpoints can correlate. Also emits a ``forge-api`` service.name tag on
each span so cross-system traces can distinguish the API surface from
the Temporal worker and LangGraph nodes.

The middleware also sets the ``X-Forge-Trace-Id`` response header so
clients (and validators) can query the OTel trace for a given request.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from opentelemetry import propagate
from starlette.middleware.base import BaseHTTPMiddleware

from forge.observability.otel import get_tracer


def _trace_id_hex(span: Any) -> str | None:
    """Extract a hex trace ID from a Span/SpanContext."""
    try:
        ctx = span.get_span_context()
        if ctx and ctx.trace_id:
            return f"{ctx.trace_id:032x}"
    except Exception:  # noqa: BLE001  # nosec B110
        # Span context extraction is best-effort; return None if it fails.
        pass
    return None


class OTelMiddleware(BaseHTTPMiddleware):
    """Create an OTel root span for each HTTP request (VAL-GOV-010)."""

    async def dispatch(self, request: Request, call_next):
        tracer = get_tracer("forge-api")
        # Honor W3C traceparent propagation if present (so Temporal
        # worker spans join the same trace as the API request).
        ctx = propagate.extract(
            {k: v for k, v in request.headers.items()}
        )
        route = request.url.path
        method = request.method
        span_name = f"{method} {route}"

        with tracer.start_as_current_span(
            span_name, context=ctx
        ) as s:
            s.set_attribute("http.method", method)
            s.set_attribute("http.route", route)
            s.set_attribute("service.name", "forge-api")
            s.set_attribute("http.url", str(request.url))
            trace_id = _trace_id_hex(s)
            if trace_id:
                request.state.otel_trace_id = trace_id

            response = await call_next(request)

            s.set_attribute("http.status_code", response.status_code)
            if trace_id:
                response.headers["X-Forge-Trace-Id"] = trace_id
            return response


def install_otel_middleware(app: FastAPI) -> None:
    """Install the OTel middleware on a FastAPI app."""
    app.add_middleware(OTelMiddleware)
