"""Work Order generator — LLM plan synthesis + pgvector file relevance search.

Given an approved Feature Node, this module generates a Work Order with:
- ``implementation_plan``: an LLM-generated plan describing how to implement
  the feature.
- ``acceptance_criteria``: an LLM-generated list of testable criteria.
- ``files_to_touch``: the top-3 most relevant file paths from the codebase
  index, identified via pgvector cosine similarity search (VAL-WORKORDER-004).
  For greenfield projects (no indexed codebase), this is empty.

LLM calls route through LiteLLM to the configured Ollama model
(VAL-WORKORDER-014) and are traced in Langfuse (VAL-WORKORDER-013).

The generator is designed to be resilient: if the LLM call fails or returns
unparseable output, a fallback plan is generated from the Feature Node's
description and architectural notes so the Work Order is still created with
non-empty fields.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.llm import traced_completion
from forge.config import settings
from forge.indexing.indexer import semantic_search
from forge.models.code_chunk import CodeChunk
from forge.models.feature_node import FeatureNode

logger = logging.getLogger(__name__)

# Number of relevant files to identify (VAL-WORKORDER-004: top-3).
TOP_K_FILES = 3

# Model used for Work Order generation (worker model for code-focused tasks).
# Per architecture: qwen2.5-coder for worker agents, but for plan synthesis
# the orchestrator model is more appropriate. We use the orchestrator model
# for plan synthesis (it's a planning task, not a coding task).
GENERATION_MODEL = settings.model_orchestrator


class GenerationError(Exception):
    """Raised when Work Order generation fails critically."""


async def find_relevant_files(
    session: AsyncSession,
    feature_node: FeatureNode,
    *,
    repo_path: str | None = None,
    top_k: int = TOP_K_FILES,
) -> list[dict[str, Any]]:
    """Find the top-K most relevant files for a Feature Node via pgvector.

    Builds a search query from the Feature Node's name, description, and
    architectural notes, embeds it via nomic-embed-text, and searches the
    code_chunks table using cosine similarity.

    Returns a list of dicts with ``file_path``, ``symbol_name``,
    ``symbol_type``, ``similarity``, and ``content`` keys, deduplicated
    by file_path and limited to ``top_k`` entries.

    For greenfield projects (no indexed codebase), returns an empty list.
    """
    # Build the search query from the Feature Node's fields.
    query_parts = [feature_node.name, feature_node.description]
    if feature_node.architectural_notes:
        query_parts.append(feature_node.architectural_notes)
    query = " ".join(query_parts)

    # Check if there are any indexed chunks at all (greenfield detection).
    count_stmt = select(func.count()).select_from(CodeChunk)
    if repo_path is not None:
        count_stmt = count_stmt.where(CodeChunk.repo_path == repo_path)
    count_result = await session.execute(count_stmt)
    total_chunks = count_result.scalar() or 0
    if total_chunks == 0:
        return []

    try:
        hits = await semantic_search(
            session,
            query,
            repo_path=repo_path,
            top_k=top_k * 5,  # over-fetch to allow dedup by file_path
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Semantic search for files_to_touch failed: %s", exc)
        return []

    # Deduplicate by file_path, keeping the highest-similarity hit per file.
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for hit in hits:
        fp = hit["file_path"]
        if fp in seen:
            continue
        seen.add(fp)
        unique.append(hit)
        if len(unique) >= top_k:
            break

    return unique


def _build_generation_prompt(
    feature_node: FeatureNode,
    relevant_files: list[dict[str, Any]],
    requirement_title: str | None = None,
    requirement_content: str | None = None,
) -> list[dict[str, str]]:
    """Build the LLM prompt for Work Order plan synthesis.

    The prompt includes the Feature Node's description, architectural notes,
    the parent PRD context (if available), and the relevant file snippets
    from the codebase index (if any).
    """
    system_msg = (
        "You are a senior software engineer generating a Work Order for an "
        "AI development platform. Given a Feature Node description and "
        "optionally relevant codebase context, produce:\n"
        "1. A concise title for the Work Order.\n"
        "2. An implementation_plan: a step-by-step plan describing how to "
        "implement the feature.\n"
        "3. acceptance_criteria: a list of testable criteria that verify "
        "the implementation is correct.\n\n"
        "Respond as JSON with keys: title (string), implementation_plan "
        "(string), acceptance_criteria (array of strings)."
    )

    user_parts: list[str] = []
    user_parts.append(f"Feature Node: {feature_node.name}")
    user_parts.append(f"Description: {feature_node.description}")

    if feature_node.architectural_notes:
        user_parts.append(f"Architectural Notes: {feature_node.architectural_notes}")

    if requirement_title:
        user_parts.append(f"Parent PRD: {requirement_title}")
    if requirement_content:
        # Truncate PRD content to avoid context overflow.
        truncated = requirement_content[:2000]
        user_parts.append(f"PRD Context (truncated):\n{truncated}")

    if relevant_files:
        file_context_parts: list[str] = ["Relevant existing files from codebase:"]
        for i, f in enumerate(relevant_files, 1):
            snippet = f.get("content", "")[:500]
            file_context_parts.append(
                f"  {i}. {f['file_path']} ({f.get('symbol_type', 'unknown')}: "
                f"{f.get('symbol_name', 'N/A')})\n"
                f"     {snippet}"
            )
        user_parts.append("\n".join(file_context_parts))
    else:
        user_parts.append(
            "No existing codebase indexed (greenfield project). "
            "Propose new file paths if appropriate."
        )

    user_parts.append(
        "\nGenerate the Work Order JSON now. The implementation_plan must be "
        "non-empty and detailed. The acceptance_criteria must have at least "
        "one entry."
    )

    return [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": "\n\n".join(user_parts)},
    ]


def _parse_llm_response(content: str) -> dict[str, Any]:
    """Parse the LLM JSON response into a dict with title, plan, criteria.

    Handles common LLM output quirks: markdown code fences, extra text
    before/after the JSON, and partial JSON. Falls back to extracting
    fields via regex if JSON parsing fails.
    """
    # Strip markdown code fences if present.
    cleaned = content.strip()
    if cleaned.startswith("```"):
        # Remove ```json or ``` fence.
        cleaned = re.sub(r"^```(?:json)?\s*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```\s*$", "", cleaned)

    # Try parsing as JSON first.
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            title = str(data.get("title", "")).strip()
            plan = str(data.get("implementation_plan", "")).strip()
            criteria = data.get("acceptance_criteria", [])
            if isinstance(criteria, str):
                criteria = [c.strip() for c in criteria.split("\n") if c.strip()]
            elif isinstance(criteria, list):
                criteria = [str(c).strip() for c in criteria if str(c).strip()]
            else:
                criteria = []
            return {"title": title, "implementation_plan": plan, "acceptance_criteria": criteria}
    except (json.JSONDecodeError, TypeError):
        pass

    # Fallback: try to extract JSON from mixed text.
    json_match = re.search(r"\{[^{}]*\}", cleaned, re.DOTALL)
    if json_match:
        try:
            data = json.loads(json_match.group())
            return _parse_llm_response(json_match.group())
        except (json.JSONDecodeError, TypeError):
            pass

    # Last resort: treat the whole response as the implementation plan.
    return {
        "title": "",
        "implementation_plan": content.strip(),
        "acceptance_criteria": [],
    }


def _fallback_plan(feature_node: FeatureNode) -> dict[str, Any]:
    """Generate a fallback plan if the LLM call fails.

    This ensures the Work Order always has non-empty implementation_plan
    and acceptance_criteria, even if the LLM is unavailable.
    """
    title = f"Implement: {feature_node.name}"
    plan_parts = [
        f"Implement the '{feature_node.name}' feature.",
        f"\nDescription: {feature_node.description}",
    ]
    if feature_node.architectural_notes:
        plan_parts.append(f"\nArchitectural Notes: {feature_node.architectural_notes}")
    plan_parts.append(
        "\n\nSteps:\n"
        "1. Analyze the Feature Node requirements.\n"
        "2. Design the implementation approach.\n"
        "3. Write the code following existing patterns.\n"
        "4. Add tests for the new functionality.\n"
        "5. Run linting and type checks."
    )
    criteria = [
        f"Feature '{feature_node.name}' is implemented per the description.",
        "All existing tests continue to pass.",
        "New tests cover the implemented functionality.",
        "Code passes linting and type checks.",
    ]
    return {
        "title": title,
        "implementation_plan": "\n".join(plan_parts),
        "acceptance_criteria": criteria,
    }


async def generate_work_order(
    session: AsyncSession,
    feature_node: FeatureNode,
    *,
    requirement_title: str | None = None,
    requirement_content: str | None = None,
    repo_path: str | None = None,
    actor: str = "system",
) -> dict[str, Any]:
    """Generate a Work Order from an approved Feature Node.

    This is the core generation function. It:
    1. Finds the top-3 relevant files via pgvector semantic search
       (VAL-WORKORDER-004).
    2. Calls the LLM via LiteLLM to synthesize the implementation plan and
       acceptance criteria (VAL-WORKORDER-003, VAL-WORKORDER-014).
    3. Traces the LLM call in Langfuse (VAL-WORKORDER-013).

    Returns a dict with:
        - ``title``: Work Order title
        - ``implementation_plan``: non-empty plan text
        - ``acceptance_criteria``: non-empty list of criteria
        - ``files_to_touch``: list of file paths (top-3, or empty for greenfield)
        - ``generation_meta``: model, usage, latency, langfuse_trace_id, file_search info

    Raises ``GenerationError`` only if both the LLM call and fallback fail
    (which should never happen since the fallback is deterministic).
    """
    # Step 1: Find relevant files via pgvector (VAL-WORKORDER-004).
    relevant_files = await find_relevant_files(
        session, feature_node, repo_path=repo_path
    )
    files_to_touch = [f["file_path"] for f in relevant_files]

    # Step 2: Call LLM for plan synthesis (VAL-WORKORDER-003, VAL-WORKORDER-014).
    messages = _build_generation_prompt(
        feature_node, relevant_files, requirement_title, requirement_content
    )

    generation_meta: dict[str, Any] = {
        "model": f"ollama/{GENERATION_MODEL}",
        "files_to_touch_count": len(files_to_touch),
        "relevant_files": [
            {"file_path": f["file_path"], "similarity": f.get("similarity", 0.0)}
            for f in relevant_files
        ],
        "greenfield": len(relevant_files) == 0,
    }

    try:
        result = traced_completion(
            messages=messages,
            model=GENERATION_MODEL,
            trace_name="forge-workorder-generation",
            session_id=str(feature_node.id),
            metadata={
                "feature_node_id": str(feature_node.id),
                "requirement_id": str(feature_node.requirement_id),
                "files_to_touch": files_to_touch,
                "actor": actor,
            },
        )
        generation_meta["usage"] = result.get("usage", {})
        generation_meta["latency_ms"] = result.get("latency_ms", 0)
        generation_meta["langfuse_trace_id"] = result.get("langfuse_trace_id")

        parsed = _parse_llm_response(result["content"])

        # Ensure non-empty fields (VAL-WORKORDER-003).
        if not parsed["implementation_plan"]:
            logger.warning("LLM returned empty implementation_plan, using fallback")
            fb = _fallback_plan(feature_node)
            parsed["implementation_plan"] = fb["implementation_plan"]
        if not parsed["acceptance_criteria"]:
            logger.warning("LLM returned empty acceptance_criteria, using fallback")
            fb = _fallback_plan(feature_node)
            parsed["acceptance_criteria"] = fb["acceptance_criteria"]
        if not parsed["title"]:
            parsed["title"] = f"Implement: {feature_node.name}"

    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM generation failed, using fallback plan: %s", exc)
        generation_meta["llm_error"] = str(exc)
        fb = _fallback_plan(feature_node)
        parsed = fb
        # Still record a trace_id placeholder.
        generation_meta["langfuse_trace_id"] = None

    return {
        "title": parsed["title"],
        "implementation_plan": parsed["implementation_plan"],
        "acceptance_criteria": parsed["acceptance_criteria"],
        "files_to_touch": files_to_touch,
        "generation_meta": generation_meta,
    }
