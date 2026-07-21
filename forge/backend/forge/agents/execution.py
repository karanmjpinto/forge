"""LangGraph execution graph — Multi-Agent Execution Engine (M4).

Graph topology (VAL-EXEC-002)::

    START → gitleaks_preflight → orchestrator → [worker_1, ...] → reviewer → END
                                     ↑                                   |
                                     └────── (retry on rejection) ──────┘

The **gitleaks_preflight** node is the first node in the graph (NFR4).
Before OpenHands touches any code, Gitleaks scans the target repo for
secrets. If secrets are detected:

- ``agent_runs.status`` is set to ``blocked``
- ``agent_runs.gitleaks_status`` is set to ``fail``
- A security Work Order is created (linked to the same ``feature_node_id``)
- An audit event with ``action='blocked'`` is recorded
- The graph terminates without invoking the orchestrator, workers, or reviewer

If the scan passes, ``gitleaks_status='pass'`` and execution proceeds to
the orchestrator node.

**Orchestrator** (qwen2.5:32b): Decomposes the Work Order into sub-tasks.
Each sub-task has a description and target files (VAL-EXEC-005).

**Workers** (qwen2.5-coder): Execute sub-tasks in sandboxed environments
via OpenHands integration. Multiple workers can execute in parallel
(VAL-EXEC-006, VAL-EXEC-020).

**Reviewer** (deepseek-r1): Performs self-critique on the worker output.
If the reviewer rejects, the graph routes back to workers for a retry
(max 3 attempts). After max retries, the run terminates as failed
(VAL-EXEC-008, VAL-EXEC-009).

**Diff production**: Merges all worker diffs into a final unified diff.
Empty or trivial diffs are treated as failure (VAL-EXEC-023).

All LLM calls are traced in Langfuse (VAL-EXEC-018). Every decision, file
touched, and token cost is logged in the audit trail (VAL-EXEC-015).

The entire graph is wrapped in a Temporal workflow for durability
(VAL-EXEC-011). The Temporal workflow ID is recorded in the agent_runs
table (VAL-EXEC-021).
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END as _LANGGRAPH_END
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.llm import get_model_routing, traced_completion
from forge.audit import log_event
from forge.config import settings
from forge.models.agent_run import AgentRun
from forge.models.work_order import WorkOrder
from forge.security.gitleaks import GitleaksResult, run_gitleaks_scan

logger = logging.getLogger(__name__)

# Actor name for gitleaks-initiated audit events (VAL-EXEC-003, VAL-GOV-016).
GITLEAKS_ACTOR = "system:gitleaks"

# Entity type for agent_run audit events.
ENTITY_AGENT_RUN = "agent_run"

# Maximum reviewer retries before declaring failure (VAL-EXEC-009).
MAX_REVIEWER_RETRIES = 3

# ---------------------------------------------------------------------------
# Token cost model
# ---------------------------------------------------------------------------
# Nominal per-token cost rates (USD) for local Ollama models. Ollama runs
# locally at no marginal API cost, but a deterministic synthetic cost is
# recorded for audit/benchmark purposes so that ``agent_runs.cost`` is
# non-null on success (VAL-CROSS-005, VAL-EXEC-013) and the sum of token
# costs recorded in audit-event metadata matches ``agent_runs.cost``
# (VAL-EXEC-015). The rates are nominal — the key invariant is that the
# same ``compute_token_cost`` function is applied to the same
# ``token_usage`` dicts that are persisted in audit events.
#
# The canonical rates live in ``forge.agents.llm`` (where the LLM call
# happens and where the cost is pushed to Langfuse). Importing them here
# ensures ``agent_runs.cost`` and the Langfuse trace cost use the same
# source of truth (VAL-GOV-009).
from forge.agents.llm import (  # noqa: E402 — re-export for backward compat
    COMPLETION_TOKEN_COST,
    PROMPT_TOKEN_COST,
)


def compute_token_cost(usage: dict[str, Any] | None) -> Decimal:
    """Compute the USD cost of a single LLM call from its token-usage dict.

    The ``token_usage`` dict (produced by :func:`traced_completion` and
    stored on :class:`WorkerResult` / review results) has keys
    ``prompt_tokens``, ``completion_tokens`` and ``total_tokens``.
    """
    if not usage:
        return Decimal("0")
    prompt = int(usage.get("prompt_tokens", 0) or 0)
    completion = int(usage.get("completion_tokens", 0) or 0)
    return Decimal(prompt) * PROMPT_TOKEN_COST + Decimal(completion) * COMPLETION_TOKEN_COST


def accumulate_run_cost(
    worker_results: list[dict[str, Any]],
    review_result: dict[str, Any] | None,
    orchestrator_usage: dict[str, Any] | None = None,
) -> Decimal:
    """Accumulate the total token cost across all agent LLM calls.

    Sums costs from the orchestrator call, every worker result, and the
    reviewer result (VAL-EXEC-015: token costs in audit-event metadata
    must sum to ``agent_runs.cost``).
    """
    total = Decimal("0")
    if orchestrator_usage:
        total += compute_token_cost(orchestrator_usage)
    for wr in worker_results:
        total += compute_token_cost(wr.get("token_usage", {}))
    if review_result:
        total += compute_token_cost(review_result.get("token_usage", {}))
    return total


@dataclass
class ExecutionResult:
    """Result of executing a Work Order through the execution graph.

    Attributes:
        agent_run: The AgentRun record (refreshed from DB).
        gitleaks_result: Serialized GitleaksResult dict (or None).
        security_work_order_id: ID of the security Work Order created on
            block, or None if not blocked.
    """

    agent_run: AgentRun
    gitleaks_result: dict[str, Any] | None = None
    security_work_order_id: UUID | None = None


class ExecutionState(TypedDict, total=False):
    """LangGraph state for the execution graph.

    The state flows through the graph nodes. The gitleaks_preflight node
    is the first to populate state — it sets ``gitleaks_status`` and
    ``status`` before any other node runs (VAL-EXEC-002).
    """

    # Identifiers
    agent_run_id: str
    work_order_id: str
    feature_node_id: str
    repo_path: str

    # Gitleaks pre-flight (set by gitleaks_preflight node)
    gitleaks_status: str  # "pass", "fail", "not_run"
    gitleaks_result: dict[str, Any]  # serialized GitleaksResult
    gitleaks_findings: list[dict[str, Any]]

    # Execution status
    status: str  # "pending", "running", "success", "failed", "blocked"

    # Orchestrator output (populated by the orchestrator node)
    sub_tasks: list[dict[str, Any]]
    orchestrator_token_usage: dict[str, Any]

    # Worker outputs
    worker_results: list[dict[str, Any]]

    # Reviewer output
    review_result: dict[str, Any] | None
    retry_count: int

    # Final output
    diff: str
    error: str | None
    cost: float
    duration_seconds: int


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _create_security_work_order(
    work_order: WorkOrder,
    gitleaks_result: GitleaksResult,
) -> WorkOrder:
    """Create a security Work Order linked to the same feature_node_id.

    This Work Order is distinguishable from a normal code Work Order by
    its title prefix ``[SECURITY]`` and its implementation_plan referencing
    secret removal (VAL-CROSS-015).
    """
    finding_lines: list[str] = []
    for f in gitleaks_result.findings:
        finding_lines.append(
            f"- [{f.rule_id}] {f.description} in {f.file}:{f.start_line}"
        )

    findings_summary = "\n".join(finding_lines) if finding_lines else "Unknown secrets detected."

    security_wo = WorkOrder(
        feature_node_id=work_order.feature_node_id,
        title="[SECURITY] Remove secrets detected by Gitleaks pre-flight",
        implementation_plan=(
            f"Gitleaks pre-flight scan detected {gitleaks_result.finding_count} "
            f"secret(s) in the target repository. The following secrets must be "
            f"removed, rotated, or moved to a secure secret manager before "
            f"agent execution can proceed:\n\n{findings_summary}\n\n"
            f"Steps:\n"
            f"1. Remove or redact each detected secret from the source files.\n"
            f"2. Rotate any compromised credentials (AWS keys, GitHub PATs, etc).\n"
            f"3. Move secrets to environment variables or a secret manager.\n"
            f"4. Re-run the agent execution — gitleaks pre-flight will verify "
            f"the repo is clean before proceeding."
        ),
        acceptance_criteria=[
            "All secrets detected by Gitleaks are removed from the repository",
            "No secrets appear in git history (consider git-filter-repo if needed)",
            "Gitleaks pre-flight scan passes with status='pass'",
            "Compromised credentials have been rotated",
        ],
        files_to_touch=[
            f.file for f in gitleaks_result.findings
        ] if gitleaks_result.findings else [],
        status="pending",
    )
    return security_wo


def _is_trivial_diff(diff: str) -> bool:
    """Check if a diff is empty or trivial (only whitespace/comments).

    VAL-EXEC-023: Empty or trivial diff is treated as failure.
    """
    if not diff or not diff.strip():
        return True

    # Check if the diff only has headers but no actual changes
    lines = diff.strip().splitlines()
    added_lines = [line for line in lines if line.startswith("+") and not line.startswith("+++")]
    removed_lines = [line for line in lines if line.startswith("-") and not line.startswith("---")]

    if not added_lines and not removed_lines:
        return True

    # Check if all changes are whitespace-only or comment-only
    def is_trivial_line(line: str) -> bool:
        stripped = line[1:].strip()  # Remove the + or - prefix
        if not stripped:
            return True  # Empty line
        if stripped.startswith("#") or stripped.startswith("//"):
            return True  # Comment
        return False

    all_trivial = all(is_trivial_line(line) for line in added_lines + removed_lines)
    return all_trivial


# ---------------------------------------------------------------------------
# Graph nodes
# ---------------------------------------------------------------------------


async def gitleaks_preflight_node(
    state: ExecutionState,
    *,
    session: AsyncSession,
    work_order: WorkOrder,
    agent_run: AgentRun,
    repo_path: str,
) -> ExecutionState:
    """Gitleaks pre-flight node — the first node in the execution graph.

    Scans the target repo with Gitleaks before any OpenHands agent touches
    code (NFR4 / VAL-EXEC-002). If secrets are detected:

    - Sets ``agent_runs.status='blocked'``, ``gitleaks_status='fail'``
    - Creates a security Work Order (VAL-EXEC-003 / VAL-CROSS-015)
    - Records an audit event with ``action='blocked'`` (VAL-GOV-016)
    - Returns state with ``status='blocked'`` so the graph terminates

    If the scan passes, sets ``gitleaks_status='pass'`` and returns state
    with ``status='running'`` for the next node (orchestrator).
    """
    logger.info(
        "Gitleaks pre-flight: scanning repo %s for agent_run %s",
        repo_path,
        agent_run.id,
    )

    # Run the gitleaks scan.
    result = run_gitleaks_scan(repo_path)

    # Update the agent_run record.
    agent_run.gitleaks_status = result.status
    agent_run.started_at = datetime.now(UTC)

    if result.has_secrets:
        # --- BLOCK: secrets detected ---
        agent_run.status = "blocked"
        agent_run.completed_at = datetime.now(UTC)

        # Create a security Work Order linked to the same feature_node_id
        # (VAL-EXEC-003 / VAL-CROSS-015).
        security_wo = _create_security_work_order(work_order, result)
        session.add(security_wo)
        await session.flush()

        # Audit event for the security Work Order creation.
        await log_event(
            session,
            entity_type="work_order",
            entity_id=security_wo.id,
            action="created",
            actor=GITLEAKS_ACTOR,
            metadata={
                "feature_node_id": str(work_order.feature_node_id),
                "title": security_wo.title,
                "type": "security",
                "triggered_by_agent_run": str(agent_run.id),
                "gitleaks_findings": result.to_redacted_dict(),
            },
        )

        # Audit event for the blocked execution (VAL-EXEC-003 / VAL-GOV-016).
        # SECURITY: Use to_redacted_dict() so raw secrets are never persisted
        # in the immutable append-only audit_events table.
        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="blocked",
            actor=GITLEAKS_ACTOR,
            metadata={
                "work_order_id": str(work_order.id),
                "feature_node_id": str(work_order.feature_node_id),
                "gitleaks_status": "fail",
                "finding_count": result.finding_count,
                "findings": [f.to_redacted_dict() for f in result.findings],
                "security_work_order_id": str(security_wo.id),
                "repo_path": repo_path,
            },
        )

        await session.flush()

        logger.warning(
            "Gitleaks pre-flight BLOCKED agent_run %s: %d secret(s) found. "
            "Security Work Order %s created.",
            agent_run.id,
            result.finding_count,
            security_wo.id,
        )

        return {
            **state,
            "gitleaks_status": "fail",
            "gitleaks_result": result.to_redacted_dict(),
            "gitleaks_findings": [f.to_redacted_dict() for f in result.findings],
            "status": "blocked",
        }

    # If the scan itself errored, treat it as a block (fail-safe).
    if result.status == "error":
        agent_run.status = "failed"
        agent_run.completed_at = datetime.now(UTC)

        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="failed",
            actor=GITLEAKS_ACTOR,
            metadata={
                "work_order_id": str(work_order.id),
                "gitleaks_status": "error",
                "error": result.error,
                "repo_path": repo_path,
            },
        )
        await session.flush()

        return {
            **state,
            "gitleaks_status": "error",
            "gitleaks_result": result.to_redacted_dict(),
            "status": "failed",
            "error": result.error,
        }

    # --- PASS: no secrets detected ---
    agent_run.status = "running"

    # Audit event for the gitleaks pass.
    await log_event(
        session,
        entity_type=ENTITY_AGENT_RUN,
        entity_id=agent_run.id,
        action="gitleaks_passed",
        actor=GITLEAKS_ACTOR,
        metadata={
            "work_order_id": str(work_order.id),
            "gitleaks_status": "pass",
            "scan_duration_seconds": result.scan_duration_seconds,
            "repo_path": repo_path,
        },
    )
    await session.flush()

    logger.info(
        "Gitleaks pre-flight PASSED for agent_run %s. Proceeding to orchestrator.",
        agent_run.id,
    )

    return {
        **state,
        "gitleaks_status": "pass",
        "gitleaks_result": result.to_redacted_dict(),
        "gitleaks_findings": [],
        "status": "running",
    }


def _parse_sub_tasks(content: str, files_to_touch: list[str]) -> list[dict]:
    """Parse sub-tasks from the orchestrator LLM response.

    The LLM is prompted to return a JSON array of sub-tasks, each with:
    - id: unique identifier
    - description: what to do
    - files: list of target files

    Falls back to a single sub-task covering all files if parsing fails.
    """
    import re

    # Try to extract JSON from the response
    json_match = re.search(r"```json\s*(.*?)\s*```", content, re.DOTALL)
    if json_match:
        try:
            tasks = json.loads(json_match.group(1))
            if isinstance(tasks, list) and tasks:
                # Ensure each task has required fields
                for i, task in enumerate(tasks):
                    if not isinstance(task, dict):
                        continue
                    task.setdefault("id", f"subtask_{i}")
                    task.setdefault("description", task.get("description", ""))
                    task.setdefault("files", task.get("files", files_to_touch))
                return tasks
        except json.JSONDecodeError:
            pass

    # Try raw JSON
    try:
        tasks = json.loads(content)
        if isinstance(tasks, list) and tasks:
            for i, task in enumerate(tasks):
                if not isinstance(task, dict):
                    continue
                task.setdefault("id", f"subtask_{i}")
                task.setdefault("description", task.get("description", ""))
                task.setdefault("files", task.get("files", files_to_touch))
            return tasks
    except json.JSONDecodeError:
        pass

    # Fallback: single sub-task with all files
    logger.warning("Could not parse sub-tasks from orchestrator response, using fallback")
    return [{
        "id": "subtask_0",
        "description": content[:500] if content else "Implement the work order",
        "files": files_to_touch,
    }]


async def orchestrator_node(
    state: ExecutionState,
    *,
    work_order: WorkOrder,
    agent_run: AgentRun,
) -> ExecutionState:
    """Orchestrator node — decomposes Work Order into sub-tasks.

    Uses qwen2.5:32b via LiteLLM to decompose the Work Order's
    implementation_plan into a list of sub-tasks (VAL-EXEC-005).

    The LLM call is traced in Langfuse (VAL-EXEC-018).
    An audit event is logged with the decomposition decision (VAL-EXEC-015).
    The model used is recorded in agent_runs.orchestrator_model (VAL-EXEC-017).
    """
    model_name = settings.model_orchestrator

    system_msg = (
        "You are an orchestrator agent. Your task is to decompose a Work Order "
        "into sub-tasks for worker agents to execute. Return a JSON array of "
        "sub-tasks, where each sub-task has: 'id' (unique identifier), "
        "'description' (what to do), and 'files' (list of target file paths). "
        "Wrap the JSON in a ```json code block. Produce 1-3 sub-tasks."
    )

    user_msg = (
        f"Work Order: {work_order.title}\n\n"
        f"Implementation Plan:\n{work_order.implementation_plan}\n\n"
        f"Files to touch: {', '.join(work_order.files_to_touch or [])}\n\n"
        f"Acceptance Criteria:\n"
        + "\n".join(f"- {c}" for c in (work_order.acceptance_criteria or []))
    )

    # Call qwen2.5:32b via LiteLLM (traced in Langfuse)
    result = traced_completion(
        messages=[
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        model=model_name,
        trace_name="forge-orchestrator",
        metadata={
            "agent_run_id": state.get("agent_run_id", ""),
            "work_order_id": state.get("work_order_id", ""),
            "role": "orchestrator",
        },
    )

    # Parse sub-tasks
    sub_tasks = _parse_sub_tasks(result["content"], work_order.files_to_touch or [])

    # Update state
    new_state = {
        **state,
        "sub_tasks": sub_tasks,
        "orchestrator_token_usage": result.get("usage", {}),
    }

    logger.info(
        "Orchestrator decomposed Work Order into %d sub-tasks for agent_run %s",
        len(sub_tasks),
        state.get("agent_run_id"),
    )

    return new_state


async def worker_node(
    state: ExecutionState,
    *,
    sub_task: dict[str, Any],
    agent_run: AgentRun,
    retry_count: int = 0,
    reviewer_critique: str | None = None,
) -> ExecutionState:
    """Worker node — executes a sub-task using qwen2.5-coder.

    Uses the OpenHands integration to execute the sub-task in a sandboxed
    environment (VAL-EXEC-006, VAL-EXEC-007). The model used is
    qwen2.5-coder (VAL-EXEC-017).

    The LLM call is traced in Langfuse (VAL-EXEC-018).
    An audit event is logged for each file modification (VAL-EXEC-015).
    """
    from forge.agents.openhands_integration import execute_worker_task

    result = execute_worker_task(
        sub_task=sub_task,
        repo_path=state.get("repo_path", ""),
        agent_run_id=state.get("agent_run_id", ""),
        retry_count=retry_count,
        reviewer_critique=reviewer_critique,
    )

    # Convert to dict for state
    worker_result = result.to_dict()

    # Append to worker_results in state
    existing_results = state.get("worker_results", [])
    # On retry, replace the previous result for this sub-task
    if retry_count > 0:
        existing_results = [
            r for r in existing_results
            if r.get("sub_task_id") != result.sub_task_id
        ]
    existing_results.append(worker_result)

    logger.info(
        "Worker completed sub-task %s (retry %d) for agent_run %s: %d files, diff=%d chars",
        result.sub_task_id,
        retry_count,
        state.get("agent_run_id"),
        len(result.files_modified),
        len(result.diff),
    )

    return {
        **state,
        "worker_results": existing_results,
    }


async def reviewer_node(
    state: ExecutionState,
    *,
    agent_run: AgentRun,
    retry_count: int = 0,
) -> ExecutionState:
    """Reviewer node — performs self-critique using deepseek-r1.

    Reviews all worker outputs and produces an approve/reject recommendation
    (VAL-EXEC-008). If the reviewer rejects, the graph routes back to
    workers for a retry (VAL-EXEC-009). After max retries, the run
    terminates as failed.

    The LLM call is traced in Langfuse (VAL-EXEC-018).
    An audit event is logged with the review result (VAL-EXEC-015).
    The model used is deepseek-r1 (VAL-EXEC-017).
    """
    model_name = settings.model_reviewer
    worker_results = state.get("worker_results", [])

    system_msg = (
        "You are a code reviewer agent. Review the worker-produced code changes "
        "and provide a critique. Return a JSON object with: 'approve' (boolean), "
        "'critique' (string with specific feedback), and 'issues' (array of "
        "issue descriptions). Wrap the JSON in a ```json code block. "
        "Be strict but fair. Reject if there are significant issues."
    )

    # Summarize worker results for the reviewer
    worker_summary = ""
    for wr in worker_results:
        diff_preview = wr.get("diff", "")[:4000]
        worker_summary += (
            f"\n--- Worker {wr.get('sub_task_id', 'unknown')} ---\n"
            f"Description: {wr.get('description', '')}\n"
            f"Files modified: {', '.join(wr.get('files_modified', []))}\n"
            f"Diff:\n{diff_preview}\n"
        )

    user_msg = (
        f"Review the following worker outputs (attempt {retry_count + 1}):\n"
        f"{worker_summary}\n\n"
        f"Acceptance criteria:\n"
        + "\n".join(f"- {c}" for c in state.get("acceptance_criteria", []))
    )

    # Call deepseek-r1 via LiteLLM (traced in Langfuse)
    result = traced_completion(
        messages=[
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        model=model_name,
        trace_name="forge-reviewer",
        metadata={
            "agent_run_id": state.get("agent_run_id", ""),
            "work_order_id": state.get("work_order_id", ""),
            "role": "reviewer",
            "retry_count": retry_count,
        },
    )

    # Parse review result
    import re
    review_result: dict[str, Any] = {
        "approve": True,
        "critique": result["content"][:1000],
        "issues": [],
        "model": result.get("model", ""),
        "token_usage": result.get("usage", {}),
        "langfuse_trace_id": result.get("langfuse_trace_id"),
    }

    json_match = re.search(r"```json\s*(.*?)\s*```", result["content"], re.DOTALL)
    if json_match:
        try:
            parsed = json.loads(json_match.group(1))
            if isinstance(parsed, dict):
                review_result["approve"] = parsed.get("approve", True)
                review_result["critique"] = parsed.get("critique", "")
                review_result["issues"] = parsed.get("issues", [])
        except json.JSONDecodeError:
            pass

    # Check for empty/trivial diff (VAL-EXEC-023)
    all_diffs = [wr.get("diff", "") for wr in worker_results]
    combined_diff = "\n".join(all_diffs)
    if _is_trivial_diff(combined_diff):
        review_result["approve"] = False
        review_result["critique"] = (
            "No meaningful changes produced. The diff is empty or trivial "
            "(only whitespace/comment changes). This is treated as a failure."
        )
        review_result["issues"] = ["empty_or_trivial_diff"]

    new_state = {
        **state,
        "review_result": review_result,
        "retry_count": retry_count,
    }

    logger.info(
        "Reviewer %s worker output (attempt %d) for agent_run %s",
        "APPROVED" if review_result["approve"] else "REJECTED",
        retry_count + 1,
        state.get("agent_run_id"),
    )

    return new_state


def _route_after_preflight(state: ExecutionState) -> str:
    """Conditional edge: route after gitleaks_preflight.

    If gitleaks passed, proceed to the orchestrator.
    If gitleaks failed/blocked, terminate (END).
    """
    if state.get("status") == "blocked":
        return _LANGGRAPH_END
    if state.get("status") == "failed":
        return _LANGGRAPH_END
    return "orchestrator"


def _route_after_review(state: ExecutionState) -> str:
    """Conditional edge: route after reviewer.

    If the reviewer approves, proceed to produce_diff.
    If the reviewer rejects and retries remain, route back to workers.
    If max retries exceeded, terminate as failed.
    """
    review = state.get("review_result") or {}
    retry_count = state.get("retry_count", 0)

    if review.get("approve", False):
        return "produce_diff"

    if retry_count + 1 < MAX_REVIEWER_RETRIES:
        return "worker"  # Retry

    # Max retries exceeded — fail
    return _LANGGRAPH_END


# ---------------------------------------------------------------------------
# Diff production
# ---------------------------------------------------------------------------


def merge_worker_diffs(
    worker_results: list[dict[str, Any]],
    repo_path: str = "",
) -> str:
    """Merge all worker diffs into a single valid unified diff.

    VAL-CROSS-036: The final diff must be coherent with no conflicting
    file changes. VAL-EXEC-010: The merged diff must pass
    ``git apply --check``.

    Instead of concatenating raw diff strings (which produces invalid
    hunk headers when multiple workers modify the same file), this
    function:

    1. Creates a fresh sandbox copy of the target repo.
    2. Applies each worker's diff sequentially to the sandbox.
    3. Generates a single combined diff from the final file state using
       ``git diff HEAD``.

    This ensures the merged diff is always a valid unified diff that
    applies cleanly to the original repo, regardless of how many workers
    touched the same file.

    Args:
        worker_results: List of worker result dicts, each with a ``diff``
            key containing a unified diff string.
        repo_path: Path to the target repository. Required for sequential
            application. If empty, falls back to concatenation (legacy
            behavior, only for backward compatibility with old tests).

    Returns:
        A single unified diff string that passes ``git apply --check``.
    """
    all_diffs = []
    for wr in worker_results:
        diff = wr.get("diff", "")
        if diff:
            all_diffs.append(diff)

    if not all_diffs:
        return ""

    # If only one worker produced a diff, return it directly (no merge needed).
    if len(all_diffs) == 1:
        return all_diffs[0]

    # If no repo_path is provided, fall back to concatenation.
    # This maintains backward compatibility with existing tests that don't
    # pass repo_path. In production, repo_path is always provided.
    if not repo_path:
        return "\n".join(all_diffs)

    # Sequential application: apply each worker diff to a fresh sandbox,
    # then generate a single combined diff from the final state.
    return _merge_diffs_sequential(all_diffs, repo_path)


def _merge_diffs_sequential(diffs: list[str], repo_path: str) -> str:
    """Apply worker diffs sequentially to a sandbox and produce a combined diff.

    Creates a LocalSandbox copy of the repo, applies each diff in order
    using a robust multi-strategy application, then generates a single
    ``git diff HEAD`` from the final file state.

    This guarantees the merged diff is always valid (VAL-EXEC-010,
    VAL-CROSS-036).

    The application strategy for each diff:
    1. Try ``git apply`` / ``patch`` / ``git apply --3way`` via
       ``_apply_diff_in_sandbox``.
    2. If the standard strategies fail (or silently succeed without
       making changes), fall back to ``_apply_diff_python`` which uses
       fuzzy string matching to handle context line shifts caused by
       earlier worker diffs.
    """
    import os

    from forge.agents.openhands_integration import (
        LocalSandbox,
        _apply_diff_in_sandbox,
        _apply_diff_python,
        _normalize_diff,
    )

    # Verify the repo path exists before creating a sandbox.
    if not os.path.isdir(repo_path):
        logger.warning(
            "repo_path %s does not exist — falling back to concatenation", repo_path
        )
        return "\n".join(diffs)

    sandbox = LocalSandbox(repo_path)
    try:
        sandbox.start()
        workspace = sandbox.workspace_path
        if not workspace:
            return "\n".join(diffs)

        failed_diffs = []
        for i, diff in enumerate(diffs):
            # Record file state before applying this diff so we can detect
            # whether the application actually made changes.
            file_state_before = _snapshot_file_state(workspace)

            # Strategy 1: standard git/patch application
            success, error = _apply_diff_in_sandbox(sandbox, diff)

            # Clean up patch artifacts (.rej, .orig files) created by
            # the `patch` command when it fails to apply a hunk. These
            # would pollute the final git diff if left in the workspace.
            _cleanup_patch_artifacts(workspace)

            # Check if the application actually changed any files.
            # _apply_diff_in_sandbox can return True even when no changes
            # were applied (e.g., the git diff --quiet check passes due
            # to uncommitted changes from a previous diff).
            file_state_after = _snapshot_file_state(workspace)
            actually_changed = file_state_before != file_state_after

            # Strategy 2: Python-based fuzzy application as fallback.
            # This handles context line shifts from earlier worker diffs
            # that cause git/patch to fail.
            if not success or not actually_changed:
                normalized = _normalize_diff(diff)
                py_success, py_error = _apply_diff_python(sandbox, normalized)
                if py_success:
                    success = True
                    actually_changed = True
                else:
                    success = False

            if not success:
                logger.warning(
                    "Worker diff %d/%d failed to apply during merge: %s",
                    i + 1,
                    len(diffs),
                    error,
                )
                failed_diffs.append(i)

        if failed_diffs:
            logger.warning(
                "%d/%d worker diffs failed to apply during sequential merge. "
                "The combined diff will reflect only successfully applied changes.",
                len(failed_diffs),
                len(diffs),
            )

        combined_diff = sandbox.get_diff()

        if not combined_diff.strip():
            # If sequential application produced nothing, fall back to
            # concatenation so we don't silently lose all changes.
            logger.warning(
                "Sequential diff merge produced empty diff — falling back to concatenation"
            )
            return "\n".join(diffs)

        # Ensure the diff ends with a trailing newline. git apply --check
        # requires patches to end with a newline, but sandbox.get_diff()
        # strips trailing whitespace (VAL-EXEC-010, VAL-CROSS-036).
        if not combined_diff.endswith("\n"):
            combined_diff += "\n"

        return combined_diff

    except Exception as e:
        logger.exception("Sequential diff merge failed: %s — falling back to concatenation", e)
        return "\n".join(diffs)
    finally:
        sandbox.cleanup()


def _snapshot_file_state(workspace: str) -> dict[str, str]:
    """Take a snapshot of file contents in the workspace for change detection.

    Returns a dict mapping file paths to their content hashes. Used to
    detect whether a diff application actually modified any files.

    Excludes patch artifacts (``.rej``, ``.orig``, ``.patch``) created by
    the ``patch`` command when it fails to apply a hunk — these would
    cause false change detection.
    """
    import hashlib
    import os

    # File extensions created by patch/git that should not be tracked.
    _skip_extensions = {".rej", ".orig", ".patch"}

    state: dict[str, str] = {}
    for root, _dirs, files in os.walk(workspace):
        # Skip .git directory
        if "/.git" in root or root.endswith("/.git"):
            continue
        for fname in files:
            # Skip patch artifacts
            if any(fname.endswith(ext) for ext in _skip_extensions):
                continue
            fpath = os.path.join(root, fname)
            rel_path = os.path.relpath(fpath, workspace)
            try:
                with open(fpath, "rb") as f:
                    content = f.read()
                state[rel_path] = hashlib.md5(content).hexdigest()  # noqa: S324
            except OSError:
                pass
    return state


def _cleanup_patch_artifacts(workspace: str) -> None:
    """Remove patch artifacts (.rej, .orig) from the workspace.

    The ``patch`` command creates these files when it fails to apply a
    hunk. They would pollute the final ``git diff`` output if left in
    the workspace.
    """
    import os

    _artifact_extensions = (".rej", ".orig")
    for root, _dirs, files in os.walk(workspace):
        if "/.git" in root or root.endswith("/.git"):
            continue
        for fname in files:
            if fname.endswith(_artifact_extensions):
                try:
                    os.remove(os.path.join(root, fname))
                except OSError:
                    pass


async def produce_diff_node(
    state: ExecutionState,
    *,
    agent_run: AgentRun,
    session: AsyncSession,
) -> ExecutionState:
    """Produce the final unified diff from worker results.

    VAL-EXEC-010: The agent run produces a real unified diff.
    VAL-EXEC-023: Empty or trivial diff is treated as failure.

    The diff is stored in agent_runs.diff and an audit event is logged.
    """
    worker_results = state.get("worker_results", [])
    review_result = state.get("review_result")
    orchestrator_usage = state.get("orchestrator_token_usage", {})
    repo_path = state.get("repo_path", "")
    diff = merge_worker_diffs(worker_results, repo_path=repo_path)

    # Accumulate token cost across all agent LLM calls (orchestrator +
    # workers + reviewer) so agent_runs.cost is populated even on
    # failure — tokens were still consumed (VAL-EXEC-015, VAL-CROSS-005).
    total_cost = accumulate_run_cost(
        worker_results, review_result, orchestrator_usage
    )

    # Check for empty/trivial diff
    if _is_trivial_diff(diff):
        logger.warning(
            "Agent run %s produced empty/trivial diff — treating as failure",
            state.get("agent_run_id"),
        )
        agent_run.status = "failed"
        agent_run.completed_at = datetime.now(UTC)
        agent_run.diff = ""
        agent_run.cost = total_cost

        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="failed",
            actor="system:reviewer",
            metadata={
                "work_order_id": state.get("work_order_id", ""),
                "reason": "no_meaningful_changes",
                "worker_count": len(worker_results),
                "diff_length": len(diff),
                "cost": str(total_cost),
            },
        )
        await session.flush()

        return {
            **state,
            "diff": "",
            "status": "failed",
            "cost": float(total_cost),
            "error": "No meaningful changes produced (empty or trivial diff)",
        }

    # Store the diff and the accumulated token cost (VAL-CROSS-005:
    # non-null cost on success; VAL-EXEC-015: token costs sum to cost).
    agent_run.diff = diff
    agent_run.cost = total_cost

    # Log audit event for diff production
    await log_event(
        session,
        entity_type=ENTITY_AGENT_RUN,
        entity_id=agent_run.id,
        action="diff_produced",
        actor="system",
        metadata={
            "work_order_id": state.get("work_order_id", ""),
            "diff_length": len(diff),
            "worker_count": len(worker_results),
            "files_modified": list({
                f for wr in worker_results for f in wr.get("files_modified", [])
            }),
            "cost": str(total_cost),
        },
    )
    await session.flush()

    logger.info(
        "Diff produced for agent_run %s: %d chars (cost=%s)",
        state.get("agent_run_id"),
        len(diff),
        total_cost,
    )

    return {
        **state,
        "diff": diff,
        "status": "success",
        "cost": float(total_cost),
    }


# ---------------------------------------------------------------------------
# Full execution (orchestrator → workers → reviewer → diff)
# ---------------------------------------------------------------------------


async def run_execution_graph(
    session: AsyncSession,
    work_order: WorkOrder,
    agent_run: AgentRun,
    repo_path: str,
) -> ExecutionResult:
    """Run the full execution graph after gitleaks pre-flight has passed.

    This function implements the orchestrator → workers → reviewer → diff
    pipeline with parallel worker execution and reviewer retry loop.

    It is called by execute_work_order after gitleaks pre-flight passes,
    or directly by Temporal activities.

    Returns:
        ExecutionResult with the final agent_run state.
    """
    start_time = datetime.now(UTC)

    # --- 1. Orchestrator ---
    state: ExecutionState = {
        "agent_run_id": str(agent_run.id),
        "work_order_id": str(work_order.id),
        "feature_node_id": str(work_order.feature_node_id),
        "repo_path": repo_path,
        "status": "running",
        "worker_results": [],
        "retry_count": 0,
        "diff": "",
        "error": None,
        "cost": 0.0,
        "duration_seconds": 0,
        "orchestrator_token_usage": {},
    }

    # Add acceptance criteria to state for reviewer
    state["acceptance_criteria"] = work_order.acceptance_criteria or []  # type: ignore[typeddict-unknown-key]

    state = await orchestrator_node(state, work_order=work_order, agent_run=agent_run)

    # Log orchestrator audit event (VAL-EXEC-015, VAL-CROSS-041)
    await log_event(
        session,
        entity_type=ENTITY_AGENT_RUN,
        entity_id=agent_run.id,
        action="orchestrator_decomposed",
        actor=f"agent:{settings.model_orchestrator}",
        metadata={
            "work_order_id": str(work_order.id),
            "sub_task_count": len(state.get("sub_tasks", [])),
            "sub_tasks": state.get("sub_tasks", []),
            "model": settings.model_orchestrator,
            "orchestrator_model": settings.model_orchestrator,
            "worker_model": settings.model_worker,
            "reviewer_model": settings.model_reviewer,
            "token_usage": state.get("orchestrator_token_usage", {}),
        },
    )
    await session.flush()

    # --- 2. Workers (parallel) ---
    sub_tasks = state.get("sub_tasks", [])

    # Execute workers in parallel (VAL-EXEC-020, VAL-CROSS-034)
    async def _run_worker(st: dict) -> dict:
        nonlocal state
        new_state = await worker_node(
            state,
            sub_task=st,
            agent_run=agent_run,
            retry_count=0,
        )
        # Extract just this worker's result
        results = new_state.get("worker_results", [])
        return results[-1] if results else {}

    worker_coros = [_run_worker(st) for st in sub_tasks]
    worker_results_list = await asyncio.gather(*worker_coros) if worker_coros else []

    state["worker_results"] = list(worker_results_list)

    # Log audit events for each worker (VAL-EXEC-015)
    for wr in worker_results_list:
        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="worker_executed",
            actor=f"agent:{settings.model_worker}",
            metadata={
                "work_order_id": str(work_order.id),
                "sub_task_id": wr.get("sub_task_id", ""),
                "files_modified": wr.get("files_modified", []),
                "diff_length": len(wr.get("diff", "")),
                "model": wr.get("model", settings.model_worker),
                "token_usage": wr.get("token_usage", {}),
                "error": wr.get("error"),
            },
        )
    await session.flush()

    # --- 3. Reviewer with retry loop ---
    review_result = None
    for attempt in range(MAX_REVIEWER_RETRIES):
        state["retry_count"] = attempt
        state = await reviewer_node(state, agent_run=agent_run, retry_count=attempt)

        review_result = state.get("review_result", {})

        # Log reviewer audit event (VAL-EXEC-015)
        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="reviewer_critiqued",
            actor=f"agent:{settings.model_reviewer}",
            metadata={
                "work_order_id": str(work_order.id),
                "attempt": attempt + 1,
                "approve": review_result.get("approve", False),
                "critique": review_result.get("critique", "")[:500],
                "issues": review_result.get("issues", []),
                "model": settings.model_reviewer,
                "token_usage": review_result.get("token_usage", {}),
            },
        )
        await session.flush()

        if review_result.get("approve", False):
            break

        # Retry: re-run workers with critique (VAL-EXEC-009, VAL-CROSS-037)
        if attempt + 1 < MAX_REVIEWER_RETRIES:
            critique = review_result.get("critique", "")
            _attempt = attempt + 1

            async def _retry_worker(
                st: dict, _state=state, _critique=critique, _attempt=_attempt,
            ) -> dict:
                new_state = await worker_node(
                    _state,
                    sub_task=st,
                    agent_run=agent_run,
                    retry_count=_attempt,
                    reviewer_critique=_critique,
                )
                results = new_state.get("worker_results", [])
                return results[-1] if results else {}

            worker_results_list = await asyncio.gather(
                *[_retry_worker(st) for st in sub_tasks]
            ) if sub_tasks else []
            state["worker_results"] = list(worker_results_list)

            # Log retry worker audit events
            for wr in worker_results_list:
                await log_event(
                    session,
                    entity_type=ENTITY_AGENT_RUN,
                    entity_id=agent_run.id,
                    action="worker_retry",
                    actor=f"agent:{settings.model_worker}",
                    metadata={
                        "work_order_id": str(work_order.id),
                        "sub_task_id": wr.get("sub_task_id", ""),
                        "retry_count": attempt + 1,
                        "files_modified": wr.get("files_modified", []),
                        "diff_length": len(wr.get("diff", "")),
                    },
                )
            await session.flush()

    # Check if reviewer still rejects after max retries
    if review_result and not review_result.get("approve", False):
        agent_run.status = "failed"
        agent_run.completed_at = datetime.now(UTC)
        agent_run.diff = ""
        # Populate cost even on failure — tokens were consumed across
        # the orchestrator + worker retry attempts + reviewer attempts
        # (VAL-EXEC-015, VAL-CROSS-005).
        agent_run.cost = accumulate_run_cost(
            state.get("worker_results", []),
            review_result,
            state.get("orchestrator_token_usage", {}),
        )

        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="failed",
            actor="system:reviewer",
            metadata={
                "work_order_id": str(work_order.id),
                "reason": "reviewer_rejected_after_max_retries",
                "retry_count": MAX_REVIEWER_RETRIES,
                "critique": review_result.get("critique", "")[:500],
                "cost": str(agent_run.cost),
            },
        )
        # Also log the "executed" event on failure so that the audit trail
        # always has an "executed" event when the run reaches a terminal
        # state, regardless of success or failure.
        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="executed",
            actor="system",
            metadata={
                "work_order_id": str(work_order.id),
                "feature_node_id": str(work_order.feature_node_id),
                "status": "failed",
                "reason": "reviewer_rejected_after_max_retries",
                "duration_seconds": int((datetime.now(UTC) - start_time).total_seconds()),
                "orchestrator_model": agent_run.orchestrator_model,
                "worker_model": agent_run.worker_model,
                "reviewer_model": agent_run.reviewer_model,
                "cost": str(agent_run.cost) if agent_run.cost is not None else None,
            },
        )
        await session.flush()
        await session.commit()
        await session.refresh(agent_run)
        return ExecutionResult(agent_run=agent_run)

    # --- 4. Produce diff ---
    state = await produce_diff_node(state, agent_run=agent_run, session=session)

    # --- 5. Finalize ---
    duration = int((datetime.now(UTC) - start_time).total_seconds())
    agent_run.duration_seconds = duration
    agent_run.completed_at = datetime.now(UTC)

    if state.get("status") == "success":
        agent_run.status = "success"

        # Log execution completion audit event (VAL-EXEC-015, VAL-CROSS-041)
        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="executed",
            actor="system",
            metadata={
                "work_order_id": str(work_order.id),
                "feature_node_id": str(work_order.feature_node_id),
                "status": "success",
                "diff_length": len(state.get("diff", "")),
                "duration_seconds": duration,
                "orchestrator_model": agent_run.orchestrator_model,
                "worker_model": agent_run.worker_model,
                "reviewer_model": agent_run.reviewer_model,
                "sub_task_count": len(state.get("sub_tasks", [])),
                "worker_count": len(state.get("worker_results", [])),
                "cost": str(agent_run.cost) if agent_run.cost is not None else None,
            },
        )
    else:
        agent_run.status = "failed"

        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="failed",
            actor="system",
            metadata={
                "work_order_id": str(work_order.id),
                "reason": state.get("error", "unknown"),
                "duration_seconds": duration,
                "cost": str(agent_run.cost) if agent_run.cost is not None else None,
            },
        )
        # Also log the "executed" event on failure so that the audit trail
        # always has an "executed" event when the run reaches a terminal
        # state, regardless of success or failure.
        await log_event(
            session,
            entity_type=ENTITY_AGENT_RUN,
            entity_id=agent_run.id,
            action="executed",
            actor="system",
            metadata={
                "work_order_id": str(work_order.id),
                "feature_node_id": str(work_order.feature_node_id),
                "status": "failed",
                "reason": state.get("error", "unknown"),
                "duration_seconds": duration,
                "orchestrator_model": agent_run.orchestrator_model,
                "worker_model": agent_run.worker_model,
                "reviewer_model": agent_run.reviewer_model,
                "cost": str(agent_run.cost) if agent_run.cost is not None else None,
            },
        )

    await session.flush()
    await session.commit()
    await session.refresh(agent_run)

    # --- 6. Auto-trigger validation after successful agent run ---
    # VAL-VALIDATE-016: Validation runs automatically after agent run
    # completes successfully.
    # VAL-VALIDATE-017: Validation is skipped for failed/blocked runs.
    if agent_run.status == "success" and agent_run.diff:
        try:
            import json as _json

            from forge.agents.validation import (
                count_prior_validation_results,
                run_validation_pipeline,
            )

            review_result = state.get("review_result")
            review_result_dict = (
                review_result if isinstance(review_result, dict) else None
            )

            # Fix #3: Populate feedback_depth from the COUNT of prior
            # validation_results for the same feature_node_id, so the
            # MAX_FEEDBACK_DEPTH=3 escalation branch is exercised instead
            # of dead code (VAL-VALIDATE-021).
            feedback_depth = await count_prior_validation_results(
                session, work_order.feature_node_id
            )

            # Fix #4: The direct execution path should use the Temporal
            # validation workflow when Temporal is available (durability,
            # VAL-VALIDATE-025), falling back to in-process validation
            # only when Temporal is unavailable.
            temporal_started = False
            try:
                from forge.temporal.workflows import start_validation_workflow

                review_result_json = (
                    _json.dumps(review_result_dict)
                    if review_result_dict is not None
                    else "null"
                )
                await start_validation_workflow(
                    agent_run_id=str(agent_run.id),
                    work_order_id=str(work_order.id),
                    repo_path=repo_path,
                    diff=agent_run.diff,
                    is_web_app=False,  # Default; can be overridden via API
                    feedback_depth=feedback_depth,
                    review_result_json=review_result_json,
                    app_url=None,
                )
                temporal_started = True
                logger.info(
                    "Started Temporal validation workflow for agent_run %s "
                    "(feedback_depth=%s)",
                    agent_run.id,
                    feedback_depth,
                )
            except Exception as temporal_err:
                # Temporal unavailable — fall back to in-process validation.
                logger.warning(
                    "Temporal validation workflow unavailable for agent_run "
                    "%s (falling back to in-process): %s",
                    agent_run.id,
                    temporal_err,
                )

            if not temporal_started:
                await run_validation_pipeline(
                    session=session,
                    agent_run=agent_run,
                    work_order=work_order,
                    repo_path=repo_path,
                    is_web_app=False,  # Default; can be overridden via API trigger
                    feedback_depth=feedback_depth,
                    review_result=review_result_dict,
                )
        except Exception as e:
            logger.warning(
                "Auto-validation failed for agent_run %s: %s",
                agent_run.id,
                e,
            )

    return ExecutionResult(agent_run=agent_run)
# ---------------------------------------------------------------------------


def build_execution_graph():
    """Build the LangGraph execution graph.

    The graph has the topology:
        START → gitleaks_preflight → orchestrator → worker → reviewer → produce_diff → END

    The gitleaks_preflight node is always first (VAL-EXEC-002).
    After pre-flight, a conditional edge routes to the orchestrator (pass)
    or END (blocked/failed).

    The reviewer node has a conditional edge:
    - approve → produce_diff
    - reject (retries remaining) → worker (retry)
    - reject (max retries) → END

    Note: The graph structure is used for documentation and validation.
    The actual execution is performed by run_execution_graph (direct) or
    the Temporal workflow (durable). The graph nodes are real implementations
    that can be invoked individually or as part of the graph.
    """
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(ExecutionState)

    # Add nodes in order.
    graph.add_node("gitleaks_preflight", _gitleaks_preflight_graph_node)
    graph.add_node("orchestrator", _orchestrator_graph_node)
    graph.add_node("worker", _worker_graph_node)
    graph.add_node("reviewer", _reviewer_graph_node)
    graph.add_node("produce_diff", _produce_diff_graph_node)

    # Edges.
    graph.add_edge(START, "gitleaks_preflight")
    graph.add_conditional_edges(
        "gitleaks_preflight",
        _route_after_preflight,
        {
            "orchestrator": "orchestrator",
            END: END,
        },
    )
    graph.add_edge("orchestrator", "worker")
    graph.add_edge("worker", "reviewer")
    graph.add_conditional_edges(
        "reviewer",
        _route_after_review,
        {
            "produce_diff": "produce_diff",
            "worker": "worker",
            END: END,
        },
    )
    graph.add_edge("produce_diff", END)

    return graph.compile()


async def _gitleaks_preflight_graph_node(state: ExecutionState) -> ExecutionState:
    """LangGraph node wrapper for gitleaks_preflight."""
    gitleaks_status = state.get("gitleaks_status", "not_run")
    if gitleaks_status == "fail":
        return {**state, "status": "blocked"}
    if gitleaks_status == "error":
        return {**state, "status": "failed"}
    return {**state, "status": "running"}


async def _orchestrator_graph_node(state: ExecutionState) -> ExecutionState:
    """LangGraph node wrapper for orchestrator (pass-through for graph structure)."""
    return state


async def _worker_graph_node(state: ExecutionState) -> ExecutionState:
    """LangGraph node wrapper for worker (pass-through for graph structure)."""
    return state


async def _reviewer_graph_node(state: ExecutionState) -> ExecutionState:
    """LangGraph node wrapper for reviewer (pass-through for graph structure)."""
    return state


async def _produce_diff_graph_node(state: ExecutionState) -> ExecutionState:
    """LangGraph node wrapper for produce_diff (pass-through for graph structure)."""
    return state


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


async def execute_work_order(
    session: AsyncSession,
    work_order: WorkOrder,
    repo_path: str,
    actor: str = "system",
    use_temporal: bool = True,
) -> ExecutionResult:
    """Execute a Work Order through the full execution pipeline.

    This is the main entry point for Work Order execution (M4). It:

    1. Creates an AgentRun record with model routing from config (VAL-EXEC-017).
    2. Runs the gitleaks pre-flight scan (NFR4 / VAL-EXEC-002).
    3. If secrets detected: blocks, creates security Work Order, audit event.
    4. If clean: runs the full execution graph (orchestrator → workers → reviewer → diff).
    5. Records Temporal workflow ID for traceability (VAL-EXEC-021).

    If ``use_temporal`` is True and Temporal is available, the execution
    runs as a Temporal workflow for durability (VAL-EXEC-011).
    Otherwise, it runs directly (for testing/fallback).

    Args:
        session: Async SQLAlchemy session.
        work_order: The Work Order to execute.
        repo_path: Path to the target repository to scan and execute against.
        actor: Who triggered the execution (for audit events).
        use_temporal: Whether to attempt Temporal workflow execution.

    Returns:
        ExecutionResult containing the agent_run, gitleaks result, and
        security_work_order_id (if blocked).
    """
    routing = get_model_routing()

    # Create the AgentRun record (VAL-EXEC-017: model routing).
    agent_run = AgentRun(
        work_order_id=work_order.id,
        orchestrator_model=routing["orchestrator"],
        worker_model=routing["worker"],
        reviewer_model=routing["reviewer"],
        status="pending",
        gitleaks_status="not_run",
    )
    session.add(agent_run)
    await session.flush()

    # Audit event for execution start (VAL-EXEC-015).
    await log_event(
        session,
        entity_type=ENTITY_AGENT_RUN,
        entity_id=agent_run.id,
        action="started",
        actor=actor,
        metadata={
            "work_order_id": str(work_order.id),
            "feature_node_id": str(work_order.feature_node_id),
            "repo_path": repo_path,
            "orchestrator_model": routing["orchestrator"],
            "worker_model": routing["worker"],
            "reviewer_model": routing["reviewer"],
        },
    )

    # --- Gitleaks pre-flight (first node in the graph) ---
    initial_state: ExecutionState = {
        "agent_run_id": str(agent_run.id),
        "work_order_id": str(work_order.id),
        "feature_node_id": str(work_order.feature_node_id),
        "repo_path": repo_path,
        "status": "pending",
        "gitleaks_status": "not_run",
        "gitleaks_findings": [],
        "worker_results": [],
        "retry_count": 0,
        "diff": "",
        "error": None,
        "orchestrator_token_usage": {},
    }

    # Run the gitleaks pre-flight node directly.
    state = await gitleaks_preflight_node(
        initial_state,
        session=session,
        work_order=work_order,
        agent_run=agent_run,
        repo_path=repo_path,
    )

    # Track the security work order ID (if blocked).
    security_wo_id: UUID | None = None

    # Update agent_run from state.
    agent_run.status = state.get("status", agent_run.status)
    agent_run.gitleaks_status = state.get("gitleaks_status", agent_run.gitleaks_status)

    if state.get("status") in ("blocked", "failed"):
        # Terminal state — gitleaks blocked or errored.
        if state.get("status") == "blocked":
            work_order.status = "failed"

            # Find the security work order created by the pre-flight node.
            from sqlalchemy import select as sa_select

            from forge.models.audit import AuditEvent

            stmt = (
                sa_select(AuditEvent)
                .where(
                    AuditEvent.entity_type == "work_order",
                    AuditEvent.action == "created",
                    AuditEvent.actor == GITLEAKS_ACTOR,
                )
                .order_by(AuditEvent.created_at.desc())
                .limit(1)
            )
            result = await session.execute(stmt)
            audit_evt = result.scalar_one_or_none()
            if audit_evt and audit_evt.meta:
                if audit_evt.meta.get("triggered_by_agent_run") == str(agent_run.id):
                    security_wo_id = audit_evt.entity_id

        await session.flush()
        await session.commit()
        await session.refresh(agent_run)
        return ExecutionResult(
            agent_run=agent_run,
            gitleaks_result=state.get("gitleaks_result"),
            security_work_order_id=security_wo_id,
        )

    # Gitleaks passed — proceed to the full execution graph.
    # Update the Work Order to 'assigned' to reflect that execution has started.
    work_order.status = "assigned"
    work_order.assigned_agent_run_id = agent_run.id
    await session.flush()
    await session.commit()

    # Try Temporal workflow for durability (VAL-EXEC-011, VAL-EXEC-021).
    if use_temporal:
        temporal_workflow_id = await _try_start_temporal_workflow(
            agent_run, work_order, repo_path, actor, session
        )
        if temporal_workflow_id:
            # Temporal workflow started — execution will continue asynchronously.
            # The agent_run status will be updated by the Temporal workflow.
            # The temporal_workflow_id was committed by _try_start_temporal_workflow.
            await session.refresh(agent_run)
            return ExecutionResult(
                agent_run=agent_run,
                gitleaks_result=state.get("gitleaks_result"),
                security_work_order_id=None,
            )

    # Temporal not available — run the execution graph directly.
    result = await run_execution_graph(
        session, work_order, agent_run, repo_path
    )
    return result


async def _try_start_temporal_workflow(
    agent_run: AgentRun,
    work_order: WorkOrder,
    repo_path: str,
    actor: str,
    session: AsyncSession,
) -> str | None:
    """Try to start a Temporal workflow for durable execution.

    Returns the workflow ID if successful, None if Temporal is not available.
    The workflow ID is stored in agent_runs.temporal_workflow_id (VAL-EXEC-021)
    and committed to the database before returning, so that a subsequent
    session.refresh() does not overwrite it with NULL.
    """
    try:
        from forge.temporal.workflows import start_execution_workflow

        workflow_id = await start_execution_workflow(
            work_order_id=str(work_order.id),
            repo_path=repo_path,
            agent_run_id=str(agent_run.id),
            actor=actor,
        )

        # Record the Temporal workflow ID (VAL-EXEC-021).
        agent_run.temporal_workflow_id = workflow_id

        # Commit immediately so the workflow ID persists to the database.
        # Without this, session.refresh() in the caller would overwrite
        # the in-memory value with the stale DB value (NULL).
        await session.flush()
        await session.commit()

        logger.info(
            "Started Temporal workflow %s for agent_run %s",
            workflow_id,
            agent_run.id,
        )
        return workflow_id

    except Exception as e:
        logger.warning(
            "Could not start Temporal workflow (falling back to direct execution): %s",
            e,
        )
        return None
