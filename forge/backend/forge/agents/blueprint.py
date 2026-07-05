"""LangGraph Blueprint Engine workflow with human-in-the-loop approval.

This module defines the LangGraph StateGraph for the Blueprint Engine (M2):
    START → extract → approval_gate (interrupt) → commit / reject → END

The ``extract`` node calls LlamaIndex + LiteLLM + Ollama to produce a Feature
Node tree from a PRD. The ``approval_gate`` node uses LangGraph ``interrupt()``
to pause execution and wait for human input (approve/reject) — satisfying
VAL-BLUEPRINT-011.

On approval, the ``commit`` node persists the proposed Feature Nodes to
Postgres with status='proposed' (the API layer transitions them to 'approved'
after the human confirms). On rejection, the ``reject`` node records the
rejection and allows re-generation (VAL-BLUEPRINT-006).

The workflow is designed to be run with a checkpointer so that state
persists across the interrupt boundary. The API layer manages the
checkpointer and thread_id for each extraction session.
"""

from __future__ import annotations

import logging
from typing import Any, TypedDict
from uuid import UUID, uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from forge.extraction.feature_extractor import (
    EmptyPRDError,
    ExtractionError,
    FeatureNodeSpec,
    extract_feature_tree,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# State schema
# ---------------------------------------------------------------------------


class BlueprintState(TypedDict, total=False):
    """State flowing through the Blueprint Engine LangGraph workflow."""

    # Input
    requirement_id: str
    prd_title: str
    prd_content: str
    prd_structured_fields: dict[str, Any] | None

    # Extraction output
    proposed_tree: list[dict[str, Any]]  # flattened node specs with temp IDs
    extraction_meta: dict[str, Any]  # model, usage, latency, langfuse_trace_id

    # Approval
    approval_decision: str | None  # "approved" or "rejected"
    approver: str | None

    # Result
    committed_node_ids: list[str]
    status: str  # "proposed", "approved", "rejected", "error"
    error: str | None


# ---------------------------------------------------------------------------
# Helpers: flatten the FeatureTree into node specs
# ---------------------------------------------------------------------------


def _flatten_tree(tree: FeatureNodeSpec, parent_temp_id: str | None = None) -> list[dict[str, Any]]:
    """Recursively flatten a FeatureTree into a list of node dicts with temp IDs."""
    temp_id = str(uuid4())
    node = {
        "temp_id": temp_id,
        "parent_temp_id": parent_temp_id,
        "name": tree.name,
        "description": tree.description,
        "architectural_notes": tree.architectural_notes,
        "dependencies": tree.dependencies,
    }
    result = [node]
    for child in tree.children:
        result.extend(_flatten_tree(child, parent_temp_id=temp_id))
    return result


def _flatten_forest(features: list[FeatureNodeSpec]) -> list[dict[str, Any]]:
    """Flatten a list of root FeatureNodeSpecs into node dicts."""
    result: list[dict[str, Any]] = []
    for root in features:
        result.extend(_flatten_tree(root, parent_temp_id=None))
    return result


# ---------------------------------------------------------------------------
# Graph nodes
# ---------------------------------------------------------------------------


def extract_node(state: BlueprintState) -> dict[str, Any]:
    """Call LlamaIndex + LiteLLM + Ollama to extract a Feature Node tree.

    On error (empty PRD, parse failure, LLM error), sets status='error'
    and the error message — the workflow short-circuits to END.
    """
    try:
        result = extract_feature_tree(
            title=state["prd_title"],
            content=state["prd_content"],
            structured_fields=state.get("prd_structured_fields"),
            requirement_id=state.get("requirement_id"),
        )
        flattened = _flatten_forest(result["tree"].features)
        return {
            "proposed_tree": flattened,
            "extraction_meta": {
                "model": result["model"],
                "usage": result["usage"],
                "latency_ms": result["latency_ms"],
                "langfuse_trace_id": result["langfuse_trace_id"],
            },
            "status": "proposed",
            "error": None,
        }
    except EmptyPRDError as exc:
        return {"status": "error", "error": str(exc), "proposed_tree": []}
    except ExtractionError as exc:
        return {"status": "error", "error": str(exc), "proposed_tree": []}
    except Exception as exc:
        logger.exception("Unexpected error during feature extraction")
        return {
            "status": "error",
            "error": f"Unexpected extraction error: {exc}",
            "proposed_tree": [],
        }


def approval_gate_node(state: BlueprintState) -> dict[str, Any]:
    """LangGraph interrupt() — pause for human approval (VAL-BLUEPRINT-011).

    The workflow pauses here and waits for human input. The caller resumes
    with a ``Command(resume="approved")`` or ``Command(resume="rejected")``.
    """
    if state.get("status") == "error":
        # Short-circuit: don't pause if extraction failed.
        return {}

    decision = interrupt(
        {
            "question": "Approve this Feature Node tree?",
            "proposed_tree": state.get("proposed_tree", []),
            "extraction_meta": state.get("extraction_meta", {}),
        }
    )
    return {"approval_decision": decision}


def commit_node(state: BlueprintState) -> dict[str, Any]:
    """On approval — signal that nodes should be committed (persisted by API).

    The API layer reads the proposed_tree and persists the nodes to Postgres.
    This node just marks the status.
    """
    return {"status": "approved"}


def reject_node(state: BlueprintState) -> dict[str, Any]:
    """On rejection — mark status as rejected, allow re-generation.

    The rejected nodes (if any were persisted as 'proposed') remain in the
    database with status='rejected'. Re-generation creates new nodes with
    new IDs (VAL-BLUEPRINT-006).
    """
    return {"status": "rejected"}


# ---------------------------------------------------------------------------
# Conditional routing
# ---------------------------------------------------------------------------


def route_after_extraction(state: BlueprintState) -> str:
    """Route to approval_gate if extraction succeeded, else END."""
    if state.get("status") == "error":
        return END
    return "approval_gate"


def route_after_approval(state: BlueprintState) -> str:
    """Route to commit or reject based on the human decision."""
    decision = state.get("approval_decision")
    if decision == "approved":
        return "commit"
    return "reject"


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------


def build_blueprint_graph():
    """Build and compile the Blueprint Engine LangGraph workflow.

    Returns a compiled graph with a MemorySaver checkpointer. The graph
    can be invoked with ``graph.invoke(initial_state, config)`` and
    resumed after interrupt with ``graph.invoke(Command(resume=...), config)``.
    """
    graph = StateGraph(BlueprintState)

    graph.add_node("extract", extract_node)
    graph.add_node("approval_gate", approval_gate_node)
    graph.add_node("commit", commit_node)
    graph.add_node("reject", reject_node)

    graph.add_edge(START, "extract")
    graph.add_conditional_edges("extract", route_after_extraction)
    graph.add_conditional_edges("approval_gate", route_after_approval)
    graph.add_edge("commit", END)
    graph.add_edge("reject", END)

    checkpointer = MemorySaver()
    return graph.compile(checkpointer=checkpointer)


def create_initial_state(
    *,
    requirement_id: UUID | str,
    prd_title: str,
    prd_content: str,
    prd_structured_fields: dict[str, Any] | None = None,
) -> BlueprintState:
    """Create the initial state for a Blueprint extraction workflow run."""
    return {
        "requirement_id": str(requirement_id),
        "prd_title": prd_title,
        "prd_content": prd_content,
        "prd_structured_fields": prd_structured_fields,
        "proposed_tree": [],
        "extraction_meta": {},
        "approval_decision": None,
        "approver": None,
        "committed_node_ids": [],
        "status": "proposed",
        "error": None,
    }
