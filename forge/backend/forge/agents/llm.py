"""LLM gateway — LiteLLM routing to Ollama with Langfuse tracing.

All LLM calls in the Blueprint Engine route through LiteLLM to the configured
Ollama model (per ``config.py`` model routing). Every call is traced in
Langfuse with prompt, response, token count, latency, and model metadata
(VAL-BLUEPRINT-012, VAL-BLUEPRINT-013).

This module provides:
- ``get_langfuse_client()`` — singleton Langfuse client (configured for the
  existing Langfuse instance on port 3000).
- ``get_litellm_llm()`` — a LlamaIndex ``LiteLLM`` LLM wrapper that routes
  to Ollama via LiteLLM (model="ollama/<configured_model>").
- ``traced_completion()`` — a helper that calls ``litellm.completion`` and
  records the trace in Langfuse via the ``@observe()`` decorator.

Langfuse v4 uses OpenTelemetry under the hood. The ``@observe()`` decorator
creates a trace context, and a nested ``@observe(as_type="generation")`` call
records the LLM call as a Langfuse "generation" observation with input,
output, model, and usage metadata.
"""

from __future__ import annotations

import os
import time
import uuid
from functools import lru_cache
from typing import Any

from langfuse import Langfuse, observe
from llama_index.llms.litellm import LiteLLM

from forge.config import settings

# ---------------------------------------------------------------------------
# Configure Langfuse environment for the default client.
# Langfuse v4 reads these env vars to initialise its OpenTelemetry exporter.
# NOTE: We use 127.0.0.1 (IPv4) because an orphaned Python SimpleHTTPServer
# on IPv6 ::1:3000 intercepts `localhost` on this host.
# ---------------------------------------------------------------------------
os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key)
os.environ.setdefault("LANGFUSE_SECRET_KEY", settings.langfuse_secret_key)
os.environ.setdefault("LANGFUSE_HOST", settings.langfuse_host)

# NOTE: litellm's built-in `success_callback = ["langfuse"]` is incompatible
# with Langfuse v4 (expects `langfuse.version.__version__` but v4 uses
# `langfuse._version.__version__`). We rely on Langfuse's `@observe()`
# decorator instead, which creates traces and generation observations
# via OpenTelemetry.


def get_model_routing() -> dict[str, str]:
    """Return the model routing configuration from settings.

    Maps agent roles to configured Ollama model names:
    - orchestrator: qwen2.5:32b (planning/coordination)
    - worker: qwen2.5-coder (code implementation)
    - reviewer: deepseek-r1 (self-critique, NOT authoritative for security)
    - embedding: nomic-embed-text (codebase indexing)
    """
    return {
        "orchestrator": settings.model_orchestrator,
        "worker": settings.model_worker,
        "reviewer": settings.model_reviewer,
        "embedding": settings.model_embedding,
    }


@lru_cache(maxsize=1)
def get_langfuse_client() -> Langfuse:
    """Return a singleton Langfuse client configured for the existing instance."""
    return Langfuse()


def get_litellm_llm(
    *,
    model: str | None = None,
    temperature: float = 0.3,
    context_window: int | None = None,
) -> LiteLLM:
    """Return a LlamaIndex LiteLLM LLM wrapper that routes to Ollama.

    The model string is ``ollama/<configured_model>`` which LiteLLM routes
    to the local Ollama instance (VAL-BLUEPRINT-012).
    """
    model_name = model or settings.model_orchestrator
    return LiteLLM(
        model=f"ollama/{model_name}",
        api_base=settings.ollama_base_url,
        temperature=temperature,
        context_window=context_window or settings.ollama_context_length,
        additional_kwargs={"timeout": 120},
    )


@observe(name="forge-llm-completion", as_type="generation")
def _do_litellm_completion(
    *,
    litellm_model: str,
    messages: list[dict[str, str]],
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inner function that performs the actual litellm.completion() call.

    The ``@observe(as_type="generation")`` decorator records this as a
    Langfuse "generation" observation within the parent trace, capturing
    input (messages), output (response), model, and usage.

    Includes retry logic for Ollama connection errors (VAL-CROSS-016):
    if the Ollama server is temporarily unreachable (e.g. during model
    loading or a brief restart), the call is retried with exponential
    backoff up to ``LLM_MAX_RETRIES`` times.
    """
    import litellm

    max_retries = 3
    base_delay = 2  # seconds

    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            start = time.time()
            response = litellm.completion(
                model=litellm_model,
                messages=messages,
                api_base=settings.ollama_base_url,
                temperature=0.3,
                timeout=120,
                metadata=metadata or {},
            )
            latency_ms = int((time.time() - start) * 1000)
            content = response.choices[0].message.content or ""
            usage = {}
            if hasattr(response, "usage") and response.usage:
                usage = {
                    "prompt_tokens": getattr(response.usage, "prompt_tokens", 0),
                    "completion_tokens": getattr(response.usage, "completion_tokens", 0),
                    "total_tokens": getattr(response.usage, "total_tokens", 0),
                }
            return {
                "content": content,
                "model": litellm_model,
                "usage": usage,
                "latency_ms": latency_ms,
            }
        except (
            litellm.exceptions.APIConnectionError,
            litellm.exceptions.ServiceUnavailableError,
            litellm.exceptions.Timeout,
            ConnectionError,
            OSError,
        ) as e:
            last_error = e
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                import logging

                logging.getLogger(__name__).warning(
                    "Ollama connection error (attempt %d/%d): %s. "
                    "Retrying in %ds...",
                    attempt + 1,
                    max_retries + 1,
                    e,
                    delay,
                )
                time.sleep(delay)
                continue
            raise
        except Exception as e:
            # For other litellm exceptions that may wrap connection errors,
            # check if it's a connection-related failure and retry.
            error_str = str(e).lower()
            connection_indicators = (
                "connection error",
                "connection refused",
                "connection reset",
                "connection aborted",
                "failed to connect",
                "max retries exceeded",
                "temporary failure in name resolution",
                "ollama",
                "apiconnectionerror",
            )
            if any(ind in error_str for ind in connection_indicators) and attempt < max_retries:
                last_error = e
                delay = base_delay * (2 ** attempt)
                import logging

                logging.getLogger(__name__).warning(
                    "Ollama connection-related error (attempt %d/%d): %s. "
                    "Retrying in %ds...",
                    attempt + 1,
                    max_retries + 1,
                    e,
                    delay,
                )
                time.sleep(delay)
                continue
            raise

    # Should not reach here, but just in case
    raise last_error  # type: ignore[misc]


@observe(name="forge-feature-extraction")
def traced_completion(
    *,
    messages: list[dict[str, str]],
    model: str | None = None,
    trace_name: str = "forge-extraction",
    session_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Call ``litellm.completion`` routing to Ollama and trace in Langfuse.

    The ``@observe()`` decorator creates a Langfuse trace, and the nested
    ``_do_litellm_completion`` (also decorated) creates a "generation"
    observation within that trace. The trace captures prompt, response,
    token count, latency, and model (VAL-BLUEPRINT-013).

    Returns a dict with:
        - ``content``: the LLM response text
        - ``model``: the model identifier used (e.g. "ollama/qwen2.5:32b")
        - ``usage``: token usage dict
        - ``latency_ms``: wall-clock latency
        - ``langfuse_trace_id``: the Langfuse trace ID
    """
    lf = get_langfuse_client()
    model_name = model or settings.model_orchestrator
    litellm_model = f"ollama/{model_name}"

    result = _do_litellm_completion(
        litellm_model=litellm_model,
        messages=messages,
        metadata={
            "trace_name": trace_name,
            "session_id": session_id,
            **(metadata or {}),
        },
    )

    # Get the Langfuse trace ID from the @observe() context.
    trace_id = lf.get_current_trace_id() or str(uuid.uuid4())

    return {
        "content": result["content"],
        "model": result["model"],
        "usage": result["usage"],
        "latency_ms": result["latency_ms"],
        "langfuse_trace_id": trace_id,
    }
