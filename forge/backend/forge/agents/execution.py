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

This module implements the gitleaks pre-flight node and the graph skeleton.
The orchestrator/worker/reviewer nodes are stubs that will be fully
implemented by the ``forge-m4-langgraph-execution`` feature.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypedDict
from uuid import UUID

from langgraph.graph import END as _LANGGRAPH_END
from sqlalchemy.ext.asyncio import AsyncSession

from forge.agents.llm import get_model_routing
from forge.audit import log_event
from forge.models.agent_run import AgentRun
from forge.models.work_order import WorkOrder
from forge.security.gitleaks import GitleaksResult, run_gitleaks_scan

logger = logging.getLogger(__name__)

# Actor name for gitleaks-initiated audit events (VAL-EXEC-003, VAL-GOV-016).
GITLEAKS_ACTOR = "system:gitleaks"

# Entity type for agent_run audit events.
ENTITY_AGENT_RUN = "agent_run"


@dataclass
class ExecutionResult:
    """Result of executing a Work Order through the gitleaks pre-flight.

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

    # Worker outputs
    worker_results: list[dict[str, Any]]

    # Reviewer output
    review_result: dict[str, Any] | None
    retry_count: int

    # Final output
    diff: str
    error: str | None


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
                "gitleaks_findings": result.to_dict(),
            },
        )

        # Audit event for the blocked execution (VAL-EXEC-003 / VAL-GOV-016).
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
                "findings": [f.to_dict() for f in result.findings],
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
            "gitleaks_result": result.to_dict(),
            "gitleaks_findings": [f.to_dict() for f in result.findings],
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
            "gitleaks_result": result.to_dict(),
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
        "gitleaks_result": result.to_dict(),
        "gitleaks_findings": [],
        "status": "running",
    }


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


# --- Stub nodes for the full execution graph ---
# These will be fully implemented by forge-m4-langgraph-execution.
# They are defined here so the graph structure is complete and the
# gitleaks_preflight node can be tested in context.


async def orchestrator_stub(state: ExecutionState) -> ExecutionState:
    """Orchestrator stub — decomposes Work Order into sub-tasks.

    Full implementation (forge-m4-langgraph-execution) will use
    qwen2.5:32b via LiteLLM to decompose the Work Order.
    """
    logger.info("Orchestrator stub called (not yet implemented)")
    return {**state, "sub_tasks": []}


async def worker_stub(state: ExecutionState) -> ExecutionState:
    """Worker stub — executes sub-tasks in OpenHands DockerWorkspace.

    Full implementation (forge-m4-langgraph-execution) will use
    qwen2.5-coder via OpenHands SDK.
    """
    logger.info("Worker stub called (not yet implemented)")
    return {**state, "worker_results": []}


async def reviewer_stub(state: ExecutionState) -> ExecutionState:
    """Reviewer stub — performs self-critique pass.

    Full implementation (forge-m4-langgraph-execution) will use
    deepseek-r1 for the review pass.
    """
    logger.info("Reviewer stub called (not yet implemented)")
    return {**state, "review_result": {"approve": True}, "retry_count": 0}


# --- Graph builder ---


def build_execution_graph():
    """Build the LangGraph execution graph.

    The graph has the topology:
        START → gitleaks_preflight → orchestrator → worker → reviewer → END

    The gitleaks_preflight node is always first (VAL-EXEC-002).
    After pre-flight, a conditional edge routes to the orchestrator (pass)
    or END (blocked/failed).

    Note: The gitleaks_preflight node requires a session, work_order, and
    agent_run that are not available at graph compile time. In practice,
    the graph is invoked with a wrapper that injects these dependencies.
    The graph structure itself is static — the dynamic data flows through
    the state.

    The orchestrator/worker/reviewer nodes are stubs that will be replaced
    by the forge-m4-langgraph-execution feature.
    """
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(ExecutionState)

    # Add nodes in order.
    graph.add_node("gitleaks_preflight", _gitleaks_preflight_graph_node)
    graph.add_node("orchestrator", orchestrator_stub)
    graph.add_node("worker", worker_stub)
    graph.add_node("reviewer", reviewer_stub)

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
    graph.add_edge("reviewer", END)

    return graph.compile()


async def _gitleaks_preflight_graph_node(state: ExecutionState) -> ExecutionState:
    """LangGraph node wrapper for gitleaks_preflight.

    This is a thin wrapper that delegates to the actual gitleaks_preflight_node.
    The session, work_order, and agent_run are injected via the state
    (serialized as IDs) and resolved by the execution orchestrator.

    In the current (gitleaks-only) implementation, the actual scan is
    performed by the API endpoint before invoking the graph. This node
    simply passes through the state that was already populated.
    """
    # The actual gitleaks scan is performed by the execute_work_order
    # function before the graph is invoked. This node exists to maintain
    # the graph structure (first node = gitleaks_preflight) and will be
    # fully wired when the Temporal workflow wraps the graph.
    gitleaks_status = state.get("gitleaks_status", "not_run")
    if gitleaks_status == "fail":
        return {**state, "status": "blocked"}
    if gitleaks_status == "error":
        return {**state, "status": "failed"}
    return {**state, "status": "running"}


async def execute_work_order(
    session: AsyncSession,
    work_order: WorkOrder,
    repo_path: str,
    actor: str = "system",
) -> ExecutionResult:
    """Execute a Work Order with Gitleaks pre-flight as the first step.

    This is the main entry point for Work Order execution (M4). It:

    1. Creates an AgentRun record with model routing from config.
    2. Runs the gitleaks pre-flight scan (NFR4).
    3. If secrets detected: blocks, creates security Work Order, audit event.
    4. If clean: sets gitleaks_status='pass', proceeds to orchestrator (stub).

    The orchestrator/worker/reviewer nodes are stubs — full implementation
    is in the forge-m4-langgraph-execution feature. For now, if gitleaks
    passes, the agent run remains in 'running' status (the graph will be
    completed by the next feature).

    Args:
        session: Async SQLAlchemy session.
        work_order: The Work Order to execute.
        repo_path: Path to the target repository to scan.
        actor: Who triggered the execution (for audit events).

    Returns:
        ExecutionResult containing the agent_run, gitleaks result, and
        security_work_order_id (if blocked).
    """
    routing = get_model_routing()

    # Create the AgentRun record.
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

    # Audit event for execution start.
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
    }

    # Run the gitleaks pre-flight node directly.
    # The full LangGraph graph will be compiled and invoked when the
    # Temporal workflow wraps it (forge-m4-langgraph-execution). For now,
    # we execute the pre-flight node directly as the first step.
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
        # Work Order status moves to 'failed' for blocked runs.
        if state.get("status") == "blocked":
            work_order.status = "failed"

            # Find the security work order created by the pre-flight node.
            # We query the audit events for the security WO creation.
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

    # Gitleaks passed — the orchestrator/worker/reviewer nodes are stubs.
    # The full execution will be implemented by forge-m4-langgraph-execution.
    # For now, we leave the agent_run in 'running' status.
    # Update the Work Order to 'assigned' to reflect that execution has started.
    work_order.status = "assigned"
    work_order.assigned_agent_run_id = agent_run.id
    await session.flush()
    await session.commit()
    await session.refresh(agent_run)
    return ExecutionResult(
        agent_run=agent_run,
        gitleaks_result=state.get("gitleaks_result"),
        security_work_order_id=None,
    )
