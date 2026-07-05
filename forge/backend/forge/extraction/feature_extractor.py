"""LlamaIndex + Ollama feature extraction for the Blueprint Engine.

Reads an approved PRD (Requirement) and proposes a Feature Node tree using
LLM extraction. LLM calls route through LiteLLM to the configured Ollama
model (VAL-BLUEPRINT-012) and are traced in Langfuse (VAL-BLUEPRINT-013).

The extraction uses a Pydantic schema for structured output: the LLM is
prompted to return a JSON tree of FeatureNodeSpec objects, which is parsed
and validated before being returned to the LangGraph workflow.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from forge.agents.llm import traced_completion
from forge.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pydantic schemas for structured LLM output
# ---------------------------------------------------------------------------


class FeatureNodeSpec(BaseModel):
    """A single Feature Node proposed by the LLM extraction.

    ``children`` allows the LLM to produce a hierarchical tree in one call.
    IDs are not assigned by the LLM; they are assigned when the nodes are
    persisted to Postgres.
    """

    name: str = Field(..., description="Short, descriptive feature name")
    description: str = Field(..., description="1-3 sentence description of the feature")
    architectural_notes: str | None = Field(
        default=None, description="Technical implementation notes (optional)"
    )
    dependencies: list[str] = Field(
        default_factory=list,
        description="Names of other features this depends on (resolved to UUIDs later)",
    )
    children: list[FeatureNodeSpec] = Field(
        default_factory=list, description="Sub-features forming a hierarchy"
    )


class FeatureTree(BaseModel):
    """Top-level structured output: a list of root Feature Node specs."""

    features: list[FeatureNodeSpec] = Field(
        ..., description="Root-level features extracted from the PRD"
    )


# ---------------------------------------------------------------------------
# Extraction prompt
# ---------------------------------------------------------------------------

EXTRACTION_PROMPT = """\
You are a senior software architect analyzing a Product Requirements Document (PRD).
Your task is to decompose the PRD into a Feature Node tree — a hierarchical breakdown
of features that can be independently implemented and validated.

For each feature, provide:
- name: a short, descriptive name
- description: 1-3 sentences explaining what the feature does
- architectural_notes: technical implementation guidance (optional)
- dependencies: names of other features this depends on
- children: sub-features that form a more granular breakdown

Guidelines:
1. Aim for 3-7 root-level features.
2. Each root feature may have 0-5 children.
3. Keep names concise (2-5 words).
4. Descriptions should be actionable and testable.
5. Dependencies should reference other feature names in this tree.

Return ONLY valid JSON in this exact schema:
{{
  "features": [
    {{
      "name": "Feature Name",
      "description": "What this feature does",
      "architectural_notes": "Technical notes (or null)",
      "dependencies": ["Other Feature Name"],
      "children": [
        {{
          "name": "Child Feature",
          "description": "Child description",
          "architectural_notes": null,
          "dependencies": [],
          "children": []
        }}
      ]
    }}
  ]
}}

PRD Title: {title}
PRD Content:
{content}

Structured Fields:
{structured_fields}

Return the JSON now. Do not include any text before or after the JSON.
"""


# ---------------------------------------------------------------------------
# Extraction logic
# ---------------------------------------------------------------------------


class ExtractionError(Exception):
    """Raised when feature extraction fails (empty PRD, LLM error, parse error)."""


class EmptyPRDError(ExtractionError):
    """Raised when the PRD content is empty or too short to extract from."""


def _validate_prd(title: str, content: str, structured_fields: dict[str, Any] | None) -> None:
    """Validate that the PRD has enough content for extraction.

    Raises EmptyPRDError if the PRD is empty or too sparse.
    """
    if not content or not content.strip():
        raise EmptyPRDError("PRD content is empty — cannot extract features")
    if len(content.strip()) < 20:
        raise EmptyPRDError(
            f"PRD content is too short ({len(content.strip())} chars) — "
            "need at least 20 characters for meaningful extraction"
        )
    if not title or not title.strip():
        raise EmptyPRDError("PRD title is empty — cannot extract features")


def _format_structured_fields(sf: dict[str, Any] | None) -> str:
    if not sf:
        return "(none)"
    lines = []
    for key, value in sf.items():
        if isinstance(value, list):
            lines.append(f"  {key}:")
            for item in value:
                lines.append(f"    - {item}")
        else:
            lines.append(f"  {key}: {value}")
    return "\n".join(lines)


def _parse_feature_tree(raw_content: str) -> FeatureTree:
    """Parse the LLM response into a FeatureTree, handling common LLM quirks."""
    # Strip markdown code fences if present
    text = raw_content.strip()
    if text.startswith("```"):
        # Remove first line (```json or ```) and last line (```)
        lines = text.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExtractionError(
            f"LLM returned invalid JSON: {exc}. Raw content (first 500 chars): "
            f"{raw_content[:500]}"
        ) from exc

    try:
        return FeatureTree.model_validate(data)
    except ValidationError as exc:
        raise ExtractionError(
            f"LLM response did not match FeatureTree schema: {exc}"
        ) from exc


def extract_feature_tree(
    *,
    title: str,
    content: str,
    structured_fields: dict[str, Any] | None = None,
    requirement_id: str | None = None,
) -> dict[str, Any]:
    """Extract a Feature Node tree from a PRD using LlamaIndex + LiteLLM + Ollama.

    This is the core extraction function. It:
    1. Validates the PRD has sufficient content (raises EmptyPRDError if not)
    2. Prompts the configured Ollama model via LiteLLM
    3. Traces the LLM call in Langfuse
    4. Parses the response into a validated FeatureTree

    Returns a dict with:
        - ``tree``: the parsed FeatureTree (Pydantic model)
        - ``model``: the model identifier used (e.g. "ollama/qwen2.5:32b")
        - ``usage``: token usage from the LLM call
        - ``latency_ms``: wall-clock latency
        - ``langfuse_trace_id``: the Langfuse trace ID
    """
    _validate_prd(title, content, structured_fields)

    prompt = EXTRACTION_PROMPT.format(
        title=title,
        content=content[:8000],  # cap context to avoid token overflow
        structured_fields=_format_structured_fields(structured_fields),
    )

    messages = [
        {
            "role": "system",
            "content": "You are a senior software architect. Return only valid JSON.",
        },
        {"role": "user", "content": prompt},
    ]

    result = traced_completion(
        messages=messages,
        model=settings.model_orchestrator,
        trace_name="forge-feature-extraction",
        session_id=str(requirement_id) if requirement_id else None,
        metadata={
            "requirement_id": str(requirement_id) if requirement_id else None,
            "prd_title": title,
            "role": "feature_extraction",
        },
    )

    tree = _parse_feature_tree(result["content"])

    if not tree.features:
        raise ExtractionError("LLM returned an empty feature tree — no features extracted")

    return {
        "tree": tree,
        "model": result["model"],
        "usage": result["usage"],
        "latency_ms": result["latency_ms"],
        "langfuse_trace_id": result["langfuse_trace_id"],
    }
