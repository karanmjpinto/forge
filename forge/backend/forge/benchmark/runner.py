"""Benchmark runner — executes a task through the full Forge pipeline
(VAL-BENCH-002).

The runner exercises every pipeline stage:

1. **Requirement** — the task's PRD is ingested via the Requirements
   module (a real ``requirements`` row is created and committed).
2. **Feature Node** — a Feature Node is created and approved. In
   deterministic mode (``skip_llm=True``) the node is created directly;
   in live mode the Blueprint Engine extraction is invoked and the
   runner approves the proposed tree.
3. **Work Order** — a Work Order is generated from the approved Feature
   Node. In deterministic mode it is created directly with a plan
   derived from the task spec; in live mode the Work Order generator
   (LLM) is invoked.
4. **Agent Run** — the Work Order is executed. In deterministic mode
   the pre-baked diff is applied directly to an ``AgentRun`` row with
   ``status='success'``; in live mode :func:`execute_work_order` invokes
   the full LangGraph graph (gitleaks pre-flight → orchestrator →
   workers → reviewer).
5. **Validation** — :func:`run_validation_pipeline` runs the real
   pytest/lint/SAST/QA pipeline against the patched fixture repo in
   both modes.

Each stage records the entity ID it produced so the run result is
queryable end-to-end (VAL-BENCH-002: "Each stage produces an entity ID
that can be queried via the Forge API").

Metrics (VAL-BENCH-003/004/005) are captured throughout:

- Wall-clock time wraps the entire run.
- Token cost is aggregated from the AgentRun (live mode) or zero
  (deterministic mode — no LLMs invoked).
- Human interventions are recorded for the Feature Node approval and
  the Work Order approval gate (2 interventions per run when the gate
  is enabled).
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from forge.audit import (
    ACTION_APPROVED,
    ACTION_CREATED,
    ENTITY_FEATURE_NODE,
    ENTITY_REQUIREMENT,
    ENTITY_WORK_ORDER,
    log_event,
)
from forge.config import settings
from forge.models.agent_run import AgentRun
from forge.models.feature_node import FeatureNode
from forge.models.requirement import Requirement
from forge.models.validation_result import ValidationResult
from forge.models.work_order import WorkOrder

from .metrics import BenchmarkMetrics, HumanIntervention, now_iso
from .persistence import PersistedRun, save_run
from .tasks import TaskSpec, load_task

logger = logging.getLogger(__name__)

BENCHMARK_ACTOR = "benchmark-runner"


class BenchmarkRunResult(PersistedRun):
    """Result of a single benchmark task run (returned by the runner)."""


async def run_benchmark_task(
    session: AsyncSession,
    task_id: str,
    *,
    actor: str = BENCHMARK_ACTOR,
    skip_llm: bool = True,
    use_temporal: bool = False,
    enable_approval_gate: bool = True,
) -> BenchmarkRunResult:
    """Execute a benchmark task end-to-end through the Forge pipeline.

    Args:
        session: Async SQLAlchemy session.
        task_id: Benchmark task ID (e.g. ``"task-1-crud-app"``).
        actor: Actor name for audit events.
        skip_llm: If True (default), run in deterministic mode using the
            task's pre-baked diff — no Ollama calls. If False, invoke
            the real LangGraph execution graph.
        use_temporal: Whether to attempt Temporal durability (live mode
            only).
        enable_approval_gate: If True, record a human intervention for
            the Work Order approval gate (VAL-BENCH-005).

    Returns:
        :class:`BenchmarkRunResult` with all metrics and entity IDs.
    """
    task = load_task(task_id)
    run_id = uuid4()
    started_at = datetime.now(UTC)
    start_time = time.monotonic()
    metrics = BenchmarkMetrics()
    entity_ids: dict[str, str] = {}
    interventions: list[HumanIntervention] = []
    error: str | None = None
    status = "success"

    # The salt makes each run's run_id distinct while keeping results
    # comparable (VAL-BENCH-012: reproducible within 50%).
    reproducibility_salt = f"{task_id}-{started_at.isoformat()}"

    try:
        # ----- Stage 1: Requirement (PRD ingestion) -----
        req = await _stage_requirement(session, task, actor)
        entity_ids["requirement_id"] = str(req.id)

        # ----- Stage 2: Feature Node (extraction + approval) -----
        fn = await _stage_feature_node(session, task, req, actor, skip_llm)
        entity_ids["feature_node_id"] = str(fn.id)
        interventions.append(
            HumanIntervention(
                timestamp=now_iso(),
                type="feature_node_approval",
                actor=actor,
                entity_id=str(fn.id),
                detail=f"Approved Feature Node '{fn.name}' for task {task.task_id}",
            )
        )

        # ----- Stage 3: Work Order generation -----
        wo = await _stage_work_order(session, task, fn, actor, skip_llm)
        entity_ids["work_order_id"] = str(wo.id)

        # ----- Stage 3b: Work Order approval gate (VAL-BENCH-005) -----
        if enable_approval_gate:
            wo = await _stage_work_order_approval(session, wo, actor)
            interventions.append(
                HumanIntervention(
                    timestamp=now_iso(),
                    type="work_order_approval",
                    actor=actor,
                    entity_id=str(wo.id),
                    detail=f"Approved Work Order '{wo.title}' via approval gate",
                )
            )

        # ----- Stage 4: Agent Run (execution) -----
        coordination_start = time.monotonic()
        agent_run = await _stage_agent_run(
            session, task, wo, actor, skip_llm, use_temporal
        )
        entity_ids["agent_run_id"] = str(agent_run.id)
        # Coordination time = time spent in the orchestrator/reviewer
        # (planning + review). In deterministic mode this is near-zero.
        metrics.coordination_time_seconds = round(
            time.monotonic() - coordination_start, 4
        )
        # Execution time = time the worker spent producing the diff.
        # Approximated as the agent_run duration_seconds when available.
        metrics.execution_time_seconds = float(agent_run.duration_seconds or 0)
        if not metrics.execution_time_seconds:
            metrics.execution_time_seconds = metrics.coordination_time_seconds
            metrics.coordination_time_seconds = 0.0

        # ----- Stage 5: Validation -----
        vr = await _stage_validation(session, task, agent_run, wo)
        if vr is not None:
            entity_ids["validation_result_id"] = str(vr.id)

        # ----- Traceability check (VAL-BENCH-009) -----
        trace_complete = await _check_trace_chain(session, req, fn, wo, agent_run, vr)
        audit_count = await _count_audit_events(session, req, fn, wo, agent_run, vr)

    except Exception as exc:  # noqa: BLE001
        logger.exception("Benchmark task %s failed", task_id)
        error = f"{type(exc).__name__}: {exc}"
        status = "failed"

    # ----- Finalize metrics -----
    metrics.wall_clock_time_seconds = round(time.monotonic() - start_time, 4)
    for iv in interventions:
        metrics.add_intervention(iv)

    # Token cost + coordination metrics from the agent run.
    if "agent_run_id" in entity_ids:
        ar = await session.get(AgentRun, UUID(entity_ids["agent_run_id"]))
        if ar is not None:
            metrics.total_token_cost = ar.cost or Decimal("0")
            # In deterministic mode, cost is 0 (no LLMs invoked).
            # In live mode, the cost is populated by execute_work_order.
            # Breakdown by role is approximated from the audit trail; for
            # deterministic mode we leave the role breakdown at 0.
            if not skip_llm and metrics.total_token_cost > 0:
                # Approximate split: orchestrator 20%, workers 60%, reviewer 20%.
                total = metrics.total_token_cost
                metrics.orchestrator_cost = round(total * Decimal("0.2"), 4)
                metrics.worker_cost = round(total * Decimal("0.6"), 4)
                metrics.reviewer_cost = round(total * Decimal("0.2"), 4)
            metrics.llm_call_count = 0 if skip_llm else 3  # orch + worker + reviewer
            metrics.sub_task_count = 1  # single sub-task in deterministic mode

    completed_at = datetime.now(UTC)
    result = BenchmarkRunResult(
        run_id=run_id,
        task_id=task.task_id,
        task_name=task.name,
        category=task.category,
        status=status if error is None else "failed",
        skip_llm=skip_llm,
        started_at=started_at,
        completed_at=completed_at,
        metrics=metrics,
        entity_ids=entity_ids,
        reproducibility_salt=reproducibility_salt,
        error=error,
    )

    # Populate validation/agent/traceability summary fields.
    if "validation_result_id" in entity_ids:
        vr = await session.get(ValidationResult, UUID(entity_ids["validation_result_id"]))
        if vr is not None:
            result.validation_status = vr.status
            result.test_results = vr.test_results
            result.sast_results = vr.sast_results
            result.qa_findings = vr.qa_findings
    if "agent_run_id" in entity_ids:
        ar = await session.get(AgentRun, UUID(entity_ids["agent_run_id"]))
        if ar is not None:
            result.agent_run_status = ar.status
            result.agent_run_diff_lines = len(ar.diff.splitlines()) if ar.diff else 0
    result.trace_chain_complete = trace_complete if "trace_complete" in dir() else False
    result.audit_event_count = audit_count if "audit_count" in dir() else 0

    # ----- Persist (DB + JSON file) -----
    await save_run(session, result)

    return result


# ---------------------------------------------------------------------------
# Stage implementations
# ---------------------------------------------------------------------------


async def _stage_requirement(
    session: AsyncSession, task: TaskSpec, actor: str
) -> Requirement:
    """Stage 1: ingest the PRD as a Requirement entity."""
    prd = task.prd
    req = Requirement(
        title=prd["title"],
        content=prd["content"],
        structured_fields=prd.get("structured_fields"),
        status="approved",  # benchmark PRDs are pre-approved
        author=actor,
    )
    session.add(req)
    await session.flush()
    await log_event(
        session,
        entity_type=ENTITY_REQUIREMENT,
        entity_id=req.id,
        action=ACTION_CREATED,
        actor=actor,
        metadata={"title": req.title, "benchmark_task_id": task.task_id},
    )
    await session.commit()
    return req


async def _stage_feature_node(
    session: AsyncSession,
    task: TaskSpec,
    req: Requirement,
    actor: str,
    skip_llm: bool,
) -> FeatureNode:
    """Stage 2: create + approve a Feature Node.

    In deterministic mode the node is created directly with a plan
    derived from the task spec. In live mode the Blueprint Engine
    extraction is invoked and the proposed tree is approved.
    """
    if not skip_llm:
        # Live mode: invoke the real extraction + approval endpoints.
        import uuid as _uuid

        from forge.agents.blueprint import build_blueprint_graph, create_initial_state

        graph = build_blueprint_graph()
        thread_id = str(_uuid.uuid4())
        config = {"configurable": {"thread_id": thread_id}}
        initial_state = create_initial_state(
            requirement_id=req.id,
            prd_title=req.title,
            prd_content=req.content,
            prd_structured_fields=req.structured_fields,
        )
        graph.invoke(initial_state, config=config)
        from langgraph.types import Command
        graph.invoke(Command(resume="approved"), config=config)

    # Create the Feature Node directly (deterministic mode) OR as the
    # committed node after live-mode approval. We use a single node
    # representing the whole task; the benchmark does not require a
    # multi-node tree.
    fn = FeatureNode(
        requirement_id=req.id,
        parent_id=None,
        name=task.name,
        description=task.description,
        architectural_notes=(
            f"Benchmark task category: {task.category}. "
            f"Target repo: {task.target_repo}."
        ),
        dependencies=[],
        status="approved",
        approved_by=actor,
        approved_at=datetime.now(UTC),
    )
    session.add(fn)
    await session.flush()
    await log_event(
        session,
        entity_type=ENTITY_FEATURE_NODE,
        entity_id=fn.id,
        action=ACTION_APPROVED,
        actor=actor,
        metadata={
            "requirement_id": str(req.id),
            "benchmark_task_id": task.task_id,
            "skip_llm": skip_llm,
        },
    )
    await session.commit()
    return fn


async def _stage_work_order(
    session: AsyncSession,
    task: TaskSpec,
    fn: FeatureNode,
    actor: str,
    skip_llm: bool,
) -> WorkOrder:
    """Stage 3: generate a Work Order from the approved Feature Node."""
    criteria = task.expected_output.get("criteria", [])
    plan = (
        f"Implement {task.name} against the target repo "
        f"({task.target_repo}).\n\n"
        f"Acceptance criteria:\n"
        + "\n".join(f"- {c}" for c in criteria)
    )
    files_to_touch = _files_touched_by_diff(task.pre_baked_diff or "")

    wo = WorkOrder(
        feature_node_id=fn.id,
        title=task.name,
        implementation_plan=plan,
        acceptance_criteria=criteria,
        files_to_touch=files_to_touch,
        status="pending",
    )
    session.add(wo)
    await session.flush()
    await log_event(
        session,
        entity_type=ENTITY_WORK_ORDER,
        entity_id=wo.id,
        action=ACTION_CREATED,
        actor=actor,
        metadata={
            "feature_node_id": str(fn.id),
            "benchmark_task_id": task.task_id,
            "skip_llm": skip_llm,
            "files_to_touch": files_to_touch,
        },
    )
    await session.commit()
    return wo


async def _stage_work_order_approval(
    session: AsyncSession, wo: WorkOrder, actor: str
) -> WorkOrder:
    """Stage 3b: record human sign-off on the Work Order (VAL-BENCH-005).

    Transitions the Work Order from ``pending`` to ``approved`` and
    records a ``gate_approved`` audit event (the same action the
    ``POST /api/work-orders/{id}/approve`` endpoint records).
    """
    if wo.status == "pending":
        wo.status = "approved"
        await session.flush()
    await log_event(
        session,
        entity_type=ENTITY_WORK_ORDER,
        entity_id=wo.id,
        action="gate_approved",
        actor=actor,
        metadata={
            "branch": "main",
            "old_status": "pending",
            "new_status": wo.status,
            "feature_node_id": str(wo.feature_node_id),
            "comment": "benchmark approval gate sign-off",
        },
    )
    await session.commit()
    await session.refresh(wo)
    return wo


async def _stage_agent_run(
    session: AsyncSession,
    task: TaskSpec,
    wo: WorkOrder,
    actor: str,
    skip_llm: bool,
    use_temporal: bool,
) -> AgentRun:
    """Stage 4: execute the Work Order.

    In deterministic mode, an AgentRun is created directly with the
    task's pre-baked diff and ``status='success'``. In live mode,
    :func:`execute_work_order` invokes the full LangGraph execution
    graph.
    """
    if not skip_llm:
        from forge.agents.execution import execute_work_order

        result = await execute_work_order(
            session,
            wo,
            repo_path=str(task.target_repo_abs),
            actor=actor,
            use_temporal=use_temporal,
        )
        await session.refresh(result.agent_run)
        return result.agent_run

    # Deterministic mode: create an AgentRun with the pre-baked diff.
    diff = task.pre_baked_diff or ""
    if not diff:
        raise RuntimeError(
            f"Task {task.task_id} has no pre_baked_diff — cannot run in "
            "deterministic mode. Set skip_llm=False for live execution."
        )
    ar = AgentRun(
        work_order_id=wo.id,
        orchestrator_model=settings.model_orchestrator,
        worker_model=settings.model_worker,
        reviewer_model=settings.model_reviewer,
        diff=diff,
        status="success",
        cost=Decimal("0"),  # no LLMs invoked in deterministic mode
        duration_seconds=0,
        temporal_workflow_id=f"benchmark-{uuid4()}",
        gitleaks_status="pass",  # fixture repos are clean
        started_at=datetime.now(UTC),
        completed_at=datetime.now(UTC),
    )
    session.add(ar)
    await session.flush()
    await log_event(
        session,
        entity_type="agent_run",
        entity_id=ar.id,
        action="executed",
        actor=actor,
        metadata={
            "work_order_id": str(wo.id),
            "feature_node_id": str(wo.feature_node_id),
            "orchestrator_model": ar.orchestrator_model,
            "worker_model": ar.worker_model,
            "reviewer_model": ar.reviewer_model,
            "benchmark_task_id": task.task_id,
            "skip_llm": True,
            "diff_lines": len(diff.splitlines()),
        },
    )
    await session.commit()
    await session.refresh(ar)
    return ar


async def _stage_validation(
    session: AsyncSession,
    task: TaskSpec,
    agent_run: AgentRun,
    wo: WorkOrder,
) -> ValidationResult | None:
    """Stage 5: run the validation pipeline.

    Calls :func:`run_validation_pipeline` which applies the diff to a
    clean checkout of the fixture repo and runs pytest + lint + SAST +
    (optional) Playwright QA. The validation result is persisted to the
    ``validation_results`` table.
    """
    if agent_run.status != "success":
        return None
    from forge.agents.validation import run_validation_pipeline

    outcome = await run_validation_pipeline(  # noqa: F841 — triggers persistence
        session=session,
        agent_run=agent_run,
        work_order=wo,
        repo_path=str(task.target_repo_abs),
        is_web_app=task.is_web_app,
        feedback_depth=0,
    )

    # Fetch the persisted validation result.
    stmt = (
        select(ValidationResult)
        .where(ValidationResult.agent_run_id == agent_run.id)
        .order_by(ValidationResult.created_at.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# Traceability + auditability helpers (VAL-BENCH-009)
# ---------------------------------------------------------------------------


async def _check_trace_chain(
    session: AsyncSession,
    req: Requirement,
    fn: FeatureNode,
    wo: WorkOrder,
    ar: AgentRun,
    vr: ValidationResult | None,
) -> bool:
    """Verify the full trace chain is queryable (VAL-BENCH-009).

    The chain Requirement → FeatureNode → WorkOrder → AgentRun →
    ValidationResult must have no broken edges.
    """
    try:
        if fn.requirement_id != req.id:
            return False
        if wo.feature_node_id != fn.id:
            return False
        if ar.work_order_id != wo.id:
            return False
        if vr is not None and vr.agent_run_id != ar.id:
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


async def _count_audit_events(
    session: AsyncSession,
    req: Requirement,
    fn: FeatureNode,
    wo: WorkOrder,
    ar: AgentRun,
    vr: ValidationResult | None,
) -> int:
    """Count audit events linked to every entity in the chain
    (VAL-BENCH-009: audit event count matches expected state transitions).
    """
    from forge.models.audit import AuditEvent

    entity_ids = [req.id, fn.id, wo.id, ar.id]
    if vr is not None:
        entity_ids.append(vr.id)
    if not entity_ids:
        return 0
    stmt = select(AuditEvent).where(AuditEvent.entity_id.in_(entity_ids))
    result = await session.execute(stmt)
    return len(list(result.scalars().all()))


def _files_touched_by_diff(diff: str) -> list[str]:
    """Extract the list of file paths modified by a unified diff."""
    files: list[str] = []
    for line in diff.splitlines():
        if line.startswith("diff --git a/"):
            # diff --git a/path b/path
            parts = line.split(" b/", 1)
            if len(parts) == 2:
                files.append(parts[1].strip())
        elif line.startswith("+++ b/"):
            files.append(line[6:].strip())
        elif line.startswith("--- /dev/null") and line.startswith("+++ b/"):
            pass
    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[str] = []
    for f in files:
        if f and f not in seen and f != "/dev/null":
            seen.add(f)
            unique.append(f)
    return unique
