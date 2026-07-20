"""Forge observability package — OpenTelemetry instrumentation (M6).

Exports the TracerProvider, in-memory span exporter, and helpers used by
the FastAPI middleware and the Temporal worker to emit cross-system
distributed traces (VAL-GOV-010).
"""

from __future__ import annotations

from forge.observability.otel import (
    InMemorySpanRecorder,
    configure_otel,
    get_span_recorder,
    get_tracer,
    span,
)

__all__ = [
    "InMemorySpanRecorder",
    "configure_otel",
    "get_span_recorder",
    "get_tracer",
    "span",
]
