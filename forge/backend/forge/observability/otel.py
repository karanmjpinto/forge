"""OpenTelemetry cross-system distributed tracing (VAL-GOV-010).

Forge emits OTel spans from the FastAPI API, the Temporal worker, and
LangGraph nodes so that a single ``trace_id`` correlates the full path:
API request → Temporal workflow start → LangGraph orchestrator/worker/
reviewer → OpenHands sandbox execution.

In production, spans are exported to an OTLP collector (Jaeger/Tempo) via
``OTEL_EXPORTER_OTLP_ENDPOINT``. In local dev (no collector running),
spans are captured by an in-memory ``InMemorySpanRecorder`` so the
``GET /api/trace/otel/{trace_id}`` endpoint can return them for
verification (VAL-GOV-010 evidence).

The module is intentionally framework-light: it configures a
``TracerProvider`` with a ``BatchSpanProcessor`` (production exporter) and
a ``SimpleSpanProcessor`` wired to the in-memory recorder (always on, so
tests and local dev always have access to emitted spans).
"""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    ConsoleSpanExporter,
    SimpleSpanProcessor,
)
from opentelemetry.trace import Tracer
from opentelemetry.trace.status import Status, StatusCode

logger = logging.getLogger(__name__)

# Service name used as the default ``service.name`` resource attribute.
SERVICE_NAME = "forge-api"

# Module-level singleton recorder. Always available so tests and the
# /api/trace/otel/{trace_id} endpoint can retrieve emitted spans without
# a collector running.
_recorder: InMemorySpanRecorder | None = None
_configured: bool = False


class InMemorySpanRecorder:
    """Captures finished spans in memory for local dev and tests.

    The recorder is appended as a ``SimpleSpanProcessor`` to the
    ``TracerProvider`` so every ended span is stored. Spans are keyed by
    their trace ID (hex string) so the ``GET /api/trace/otel/{trace_id}``
    endpoint can return all spans for a given trace.

    This is NOT a replacement for a real collector — it has no persistence
    and a bounded ring buffer to avoid unbounded memory growth.
    """

    def __init__(self, max_spans_per_trace: int = 256) -> None:
        self._spans: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._max = max_spans_per_trace

    def export(self, spans: list[Any]) -> None:
        """SpanExporter interface — called by the SDK with finished spans."""
        for span in spans:
            ctx = span.get_span_context()
            trace_id = f"{ctx.trace_id:032x}"
            span_id = f"{ctx.span_id:016x}"
            entry: dict[str, Any] = {
                "trace_id": trace_id,
                "span_id": span_id,
                "parent_span_id": (
                    f"{span.parent.span_id:016x}" if span.parent else None
                ),
                "name": span.name,
                "start_time_unix_nano": span.start_time,
                "end_time_unix_nano": span.end_time,
                "status": str(span.status.status_code),
                "attributes": dict(span.attributes) if span.attributes else {},
                "resource": (
                    dict(span.resource.attributes) if span.resource else {}
                ),
            }
            bucket = self._spans[trace_id]
            if len(bucket) < self._max:
                bucket.append(entry)

    def get_spans(self, trace_id: str) -> list[dict[str, Any]]:
        """Return all spans for a trace ID (hex string), ordered by start time."""
        spans = list(self._spans.get(trace_id, []))
        spans.sort(key=lambda s: s["start_time_unix_nano"])
        return spans

    def all_trace_ids(self) -> list[str]:
        return list(self._spans.keys())

    def clear(self) -> None:
        self._spans.clear()


def configure_otel(service_name: str = SERVICE_NAME) -> TracerProvider:
    """Configure the global TracerProvider with exporters.

    Idempotent: safe to call multiple times. Returns the active provider.

    Exporters:
    - In-memory recorder (always on) — for /api/trace/otel/{trace_id}.
    - ConsoleSpanExporter — only if ``FORGE_OTEL_CONSOLE=true`` (debug).
    - OTLP exporter — only if ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set (prod).
    """
    global _recorder, _configured

    if _configured:
        return trace.get_tracer_provider()  # type: ignore[return-value]

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": "0.1.0",
        }
    )
    provider = TracerProvider(resource=resource)

    # Always-on in-memory recorder.
    _recorder = InMemorySpanRecorder()
    provider.add_span_processor(
        SimpleSpanProcessor(_ConsoleAdapter(_recorder))
    )

    # Optional console exporter (debug).
    if os.environ.get("FORGE_OTEL_CONSOLE", "").lower() in ("1", "true", "yes"):
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    # Optional OTLP exporter (production). We import lazily so the
    # opentelemetry-exporter-otlp package is only required when actually
    # used — keeps the local dev install minimal.
    otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            provider.add_span_processor(
                SimpleSpanProcessor(OTLPSpanExporter(endpoint=otlp_endpoint))
            )
            logger.info("OTel OTLP exporter configured for %s", otlp_endpoint)
        except ImportError:
            logger.warning(
                "OTEL_EXPORTER_OTLP_ENDPOINT set but opentelemetry-exporter-otlp "
                "is not installed; spans will only be captured in-memory."
            )

    trace.set_tracer_provider(provider)
    _configured = True
    logger.info("OpenTelemetry configured (service.name=%s)", service_name)
    return provider


class _ConsoleAdapter:
    """Adapter wrapping the InMemorySpanRecorder to satisfy the SpanExporter protocol.

    The OTel SDK's SimpleSpanProcessor calls ``export(spans)`` with a list
    of ``Span`` objects. The recorder's ``export`` method accepts that list
    directly. This adapter exists so we can pass the recorder as an
    exporter to ``SimpleSpanProcessor`` without subclassing
    ``SpanExporter`` (which requires additional methods we don't need for
    in-memory capture).
    """

    def __init__(self, recorder: InMemorySpanRecorder) -> None:
        self._recorder = recorder

    def export(self, spans: list[Any]) -> None:
        self._recorder.export(spans)

    def shutdown(self) -> None:
        pass

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True


def get_tracer(name: str = "forge") -> Tracer:
    """Return a tracer from the configured provider.

    If ``configure_otel`` hasn't been called yet, falls back to the
    proxy tracer (which becomes real once a provider is set).
    """
    return trace.get_tracer(name)


def get_span_recorder() -> InMemorySpanRecorder | None:
    """Return the in-memory span recorder singleton, or None if not configured."""
    return _recorder


@contextmanager
def span(
    name: str,
    *,
    attributes: dict[str, Any] | None = None,
    service_name: str | None = None,
):
    """Context manager that creates an OTel span.

    Usage::

        with span("orchestrator.plan", attributes={"work_order_id": str(wo_id)}):
            ...

    The ``service_name`` attribute is set on the span so multi-service
    traces can distinguish forge-api, temporal-worker, langgraph-node, and
    openhands spans (VAL-GOV-010 evidence).
    """
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as s:  # type: Span
        if attributes:
            for k, v in attributes.items():
                try:
                    s.set_attribute(k, v)
                except Exception:  # noqa: BLE001  # nosec B110
                    # set_attribute can raise on non-serializable values;
                    # silently skip — span attributes are best-effort.
                    pass
        if service_name:
            s.set_attribute("service.name", service_name)
        try:
            yield s
            s.set_status(Status(StatusCode.OK))
        except Exception as exc:
            s.set_status(Status(StatusCode.ERROR, str(exc)))
            s.record_exception(exc)
            raise
