"""Unit tests for VAL-GOV-009: Langfuse traces record token usage AND cost.

These tests verify that:
- ``forge.agents.llm`` computes a USD cost from token usage using the same
  rates as ``forge.agents.execution.compute_token_cost``.
- The cost is pushed to Langfuse via ``update_current_generation`` with
  ``usage_details`` (including ``totalCost``) and ``cost_details``.
- The cost is included in the dict returned by ``traced_completion`` so
  callers (e.g. execution.py) can access it.
- The cost in the Langfuse usage update is consistent with
  ``agent_runs.cost`` (computed by ``compute_token_cost`` in execution.py)
  within rounding tolerance.

The tests mock ``litellm.completion`` and the Langfuse client so they run
without an Ollama or Langfuse server.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from forge.agents import llm as llm_mod
from forge.agents.execution import compute_token_cost

# ---------------------------------------------------------------------------
# Helpers — fake litellm completion response
# ---------------------------------------------------------------------------


def _fake_response(
    content: str = "hello",
    prompt_tokens: int = 100,
    completion_tokens: int = 200,
) -> SimpleNamespace:
    """Build a fake litellm.completion response with a usage object."""
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        ),
    )


# ---------------------------------------------------------------------------
# compute_call_cost — same rates as execution.compute_token_cost
# ---------------------------------------------------------------------------


class TestComputeCallCost:
    """``llm.compute_call_cost`` must match ``execution.compute_token_cost``."""

    def test_zero_usage_returns_zero(self):
        assert llm_mod.compute_call_cost({}) == Decimal("0")
        assert llm_mod.compute_call_cost(None) == Decimal("0")

    def test_prompt_only_cost(self):
        usage = {"prompt_tokens": 1000, "completion_tokens": 0}
        expected = Decimal("0.001")  # 1000 * 0.000001
        assert llm_mod.compute_call_cost(usage) == expected
        # Must match execution.compute_token_cost exactly.
        assert llm_mod.compute_call_cost(usage) == compute_token_cost(usage)

    def test_completion_only_cost(self):
        usage = {"prompt_tokens": 0, "completion_tokens": 1000}
        expected = Decimal("0.002")  # 1000 * 0.000002
        assert llm_mod.compute_call_cost(usage) == expected
        assert llm_mod.compute_call_cost(usage) == compute_token_cost(usage)

    def test_mixed_tokens_cost_matches_execution(self):
        usage = {"prompt_tokens": 1500, "completion_tokens": 700}
        assert llm_mod.compute_call_cost(usage) == compute_token_cost(usage)

    def test_same_rates_as_execution_constants(self):
        """The rate constants in llm.py and execution.py must be identical."""
        from forge.agents.execution import (
            COMPLETION_TOKEN_COST as EXEC_COMPLETION,
        )
        from forge.agents.execution import (
            PROMPT_TOKEN_COST as EXEC_PROMPT,
        )

        assert llm_mod.PROMPT_TOKEN_COST == EXEC_PROMPT
        assert llm_mod.COMPLETION_TOKEN_COST == EXEC_COMPLETION


# ---------------------------------------------------------------------------
# _do_litellm_completion — pushes cost to Langfuse, returns cost in dict
# ---------------------------------------------------------------------------


class TestDoLitellmCompletionCost:
    """``_do_litellm_completion`` records cost in Langfuse and the return dict."""

    def _run_completion(self, prompt_tokens: int, completion_tokens: int):
        """Run ``_do_litellm_completion`` with a mocked litellm + Langfuse.

        Returns ``(result, mock_langfuse)``.
        """
        mock_langfuse = MagicMock()
        with patch.object(llm_mod, "get_langfuse_client", return_value=mock_langfuse), \
             patch("litellm.completion") as mock_completion:
            mock_completion.return_value = _fake_response(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            result = llm_mod._do_litellm_completion(
                litellm_model="ollama/qwen2.5:32b",
                messages=[{"role": "user", "content": "hi"}],
                metadata={},
            )
        return result, mock_langfuse

    def test_returns_cost_in_dict(self):
        result, _ = self._run_completion(prompt_tokens=100, completion_tokens=200)
        assert "cost" in result
        assert "input_cost" in result
        assert "output_cost" in result
        assert "total_cost" in result
        # 100 * 0.000001 + 200 * 0.000002 = 0.0001 + 0.0004 = 0.0005
        assert result["total_cost"] == pytest.approx(0.0005, rel=1e-9)
        assert result["cost"] == result["total_cost"]

    def test_total_cost_is_positive_when_tokens_used(self):
        result, _ = self._run_completion(prompt_tokens=10, completion_tokens=5)
        assert result["total_cost"] > 0.0

    def test_total_cost_zero_when_no_tokens(self):
        result, _ = self._run_completion(prompt_tokens=0, completion_tokens=0)
        assert result["total_cost"] == 0.0

    def test_update_current_generation_called_with_usage_and_cost(self):
        result, mock_langfuse = self._run_completion(
            prompt_tokens=100, completion_tokens=200,
        )
        # ``update_current_generation`` must be called exactly once.
        assert mock_langfuse.update_current_generation.called, (
            "update_current_generation was not called"
        )
        call_kwargs = mock_langfuse.update_current_generation.call_args.kwargs

        # usage_details must include input, output, total token counts.
        usage_details = call_kwargs.get("usage_details") or {}
        assert usage_details["input"] == 100
        assert usage_details["output"] == 200
        assert usage_details["total"] == 300

        # usage_details must include inputCost, outputCost, totalCost.
        assert usage_details["inputCost"] == pytest.approx(0.0001, rel=1e-9)
        assert usage_details["outputCost"] == pytest.approx(0.0004, rel=1e-9)
        assert usage_details["totalCost"] == pytest.approx(0.0005, rel=1e-9)
        assert usage_details["totalCost"] > 0

        # cost_details must also be populated (Langfuse v4 split API).
        cost_details = call_kwargs.get("cost_details") or {}
        assert cost_details["total"] == pytest.approx(0.0005, rel=1e-9)

    def test_langfuse_cost_matches_execution_compute_token_cost(self):
        """The totalCost pushed to Langfuse must match
        ``execution.compute_token_cost`` within rounding tolerance."""
        prompt_tokens, completion_tokens = 1234, 5678
        result, mock_langfuse = self._run_completion(
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
        )
        call_kwargs = mock_langfuse.update_current_generation.call_args.kwargs
        langfuse_total_cost = call_kwargs["usage_details"]["totalCost"]

        # What execution.py would compute for agent_runs.cost.
        exec_cost = float(
            compute_token_cost(
                {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                }
            )
        )
        # Consistent within rounding tolerance (1e-9 relative).
        assert langfuse_total_cost == pytest.approx(exec_cost, rel=1e-9)
        # And the returned dict cost must also match.
        assert result["total_cost"] == pytest.approx(exec_cost, rel=1e-9)

    def test_langfuse_failure_does_not_break_llm_call(self):
        """If ``update_current_generation`` raises, the LLM result is still returned."""
        mock_langfuse = MagicMock()
        mock_langfuse.update_current_generation.side_effect = RuntimeError(
            "langfuse down"
        )
        with patch.object(llm_mod, "get_langfuse_client", return_value=mock_langfuse), \
             patch("litellm.completion") as mock_completion:
            mock_completion.return_value = _fake_response(
                prompt_tokens=50, completion_tokens=50,
            )
            result = llm_mod._do_litellm_completion(
                litellm_model="ollama/qwen2.5:32b",
                messages=[{"role": "user", "content": "hi"}],
                metadata={},
            )
        # The LLM call still succeeds with cost computed locally.
        assert result["content"] == "hello"
        assert result["total_cost"] == pytest.approx(
            float(Decimal("50") * Decimal("0.000001") + Decimal("50") * Decimal("0.000002")),
            rel=1e-9,
        )


# ---------------------------------------------------------------------------
# traced_completion — propagates cost into the returned dict
# ---------------------------------------------------------------------------


class TestTracedCompletionCostPropagation:
    """``traced_completion`` must include cost fields in its return dict."""

    def test_traced_completion_returns_cost_fields(self):
        mock_langfuse = MagicMock()
        with patch.object(llm_mod, "get_langfuse_client", return_value=mock_langfuse), \
             patch("litellm.completion") as mock_completion:
            mock_completion.return_value = _fake_response(
                prompt_tokens=300, completion_tokens=400,
            )
            result = llm_mod.traced_completion(
                messages=[{"role": "user", "content": "hi"}],
                trace_name="test-trace",
            )
        # Cost fields present.
        assert "cost" in result
        assert "input_cost" in result
        assert "output_cost" in result
        assert "total_cost" in result
        # 300 * 0.000001 + 400 * 0.000002 = 0.0003 + 0.0008 = 0.0011
        assert result["total_cost"] == pytest.approx(0.0011, rel=1e-9)
        # Existing fields still present (no regression).
        assert "content" in result
        assert "model" in result
        assert "usage" in result
        assert "latency_ms" in result
        assert "langfuse_trace_id" in result
