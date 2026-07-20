"""Temporal workflow for durable agent execution (M4).

Wraps the LangGraph execution graph in a Temporal workflow for durability
(VAL-EXEC-011). If the Forge Worker process crashes mid-workflow, the
Temporal workflow remains in a non-terminal state and resumes from the
last completed activity when a new worker starts.

Workflow topology (mirrors the LangGraph graph)::

    gitleaks_preflight → orchestrator → [workers in parallel] → reviewer → produce_diff → finalize
                                              ↑                        |
                                              └── (retry on reject) ───┘

Each step is a Temporal activity with retry policy and timeout. Activities
are idempotent where possible (audit events include attempt numbers).

The Temporal workflow ID is recorded in agent_runs.temporal_workflow_id
(VAL-EXEC-021).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from forge.config import settings

logger = logging.getLogger(__name__)

# Retry policy for activities (VAL-EXEC-016).
DEFAULT_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=3,
    non_retryable_error_types=[],
)

# Activity timeouts.
ACTIVITY_START_TO_CLOSE = timedelta(seconds=300)  # 5 min per activity
ACTIVITY_SCHEDULE_TO_CLOSE = timedelta(seconds=600)  # 10 min total

# Maximum reviewer retries (VAL-EXEC-009).
MAX_REVIEWER_RETRIES = 3


# ---------------------------------------------------------------------------
# Activities
# ---------------------------------------------------------------------------


@activity.defn
async def gitleaks_preflight_activity(
    repo_path: str,
    agent_run_id: str,
) -> dict[str, Any]:
    """Run gitleaks pre-flight scan and update the database.

    This activity wraps the gitleaks_preflight_node from the execution graph.
    It is the first activity in the workflow (VAL-EXEC-002).
    """
    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.execution import gitleaks_preflight_node
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun
    from forge.models.work_order import WorkOrder

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, _parse_uuid(agent_run_id))
        if agent_run is None:
            raise ValueError(f"agent_run {agent_run_id} not found")

        work_order = await session.get(WorkOrder, agent_run.work_order_id)
        if work_order is None:
            raise ValueError(f"work_order {agent_run.work_order_id} not found")

        state = await gitleaks_preflight_node(
            {
                "agent_run_id": agent_run_id,
                "work_order_id": str(work_order.id),
                "repo_path": repo_path,
                "status": "pending",
                "gitleaks_status": "not_run",
                "gitleaks_findings": [],
            },
            session=session,
            work_order=work_order,
            agent_run=agent_run,
            repo_path=repo_path,
        )

        await session.commit()

        return {
            "status": state.get("status", "running"),
            "gitleaks_status": state.get("gitleaks_status", "not_run"),
            "gitleaks_result": state.get("gitleaks_result"),
        }


@activity.defn
async def orchestrator_activity(
    work_order_id: str,
    agent_run_id: str,
) -> str:
    """Decompose work order into sub-tasks using qwen2.5:32b.

    Returns a JSON string containing sub_tasks and orchestrator token usage.
    """
    import json

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.execution import orchestrator_node
    from forge.audit import log_event
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun
    from forge.models.work_order import WorkOrder

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, _parse_uuid(agent_run_id))
        if agent_run is None:
            raise ValueError(f"agent_run {agent_run_id} not found")

        work_order = await session.get(WorkOrder, _parse_uuid(work_order_id))
        if work_order is None:
            raise ValueError(f"work_order {work_order_id} not found")

        state = await orchestrator_node(
            {
                "agent_run_id": agent_run_id,
                "work_order_id": work_order_id,
                "repo_path": "",
            },
            work_order=work_order,
            agent_run=agent_run,
        )

        sub_tasks = state.get("sub_tasks", [])
        orchestrator_usage = state.get("orchestrator_token_usage", {})

        # Log audit event (VAL-EXEC-015, VAL-CROSS-041)
        await log_event(
            session,
            entity_type="agent_run",
            entity_id=agent_run.id,
            action="orchestrator_decomposed",
            actor=f"agent:{settings.model_orchestrator}",
            metadata={
                "work_order_id": work_order_id,
                "sub_task_count": len(sub_tasks),
                "sub_tasks": sub_tasks,
                "model": settings.model_orchestrator,
                "orchestrator_model": settings.model_orchestrator,
                "worker_model": settings.model_worker,
                "reviewer_model": settings.model_reviewer,
                "token_usage": orchestrator_usage,
            },
        )
        await session.commit()

        return json.dumps({
            "sub_tasks": sub_tasks,
            "token_usage": orchestrator_usage,
        })


@activity.defn
async def worker_activity(
    sub_task_json: str,
    repo_path: str,
    agent_run_id: str,
    retry_count: int,
    reviewer_critique: str | None,
) -> str:
    """Execute a single sub-task using qwen2.5-coder.

    Returns a JSON string of the WorkerResult.
    """
    import json

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.openhands_integration import execute_worker_task
    from forge.audit import log_event
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun

    sub_task = json.loads(sub_task_json)

    # Execute the worker task
    result = execute_worker_task(
        sub_task=sub_task,
        repo_path=repo_path,
        agent_run_id=agent_run_id,
        retry_count=retry_count,
        reviewer_critique=reviewer_critique,
    )

    # Log audit event
    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, _parse_uuid(agent_run_id))
        if agent_run:
            action = "worker_retry" if retry_count > 0 else "worker_executed"
            await log_event(
                session,
                entity_type="agent_run",
                entity_id=agent_run.id,
                action=action,
                actor=f"agent:{settings.model_worker}",
                metadata={
                    "sub_task_id": result.sub_task_id,
                    "retry_count": retry_count,
                    "files_modified": result.files_modified,
                    "diff_length": len(result.diff),
                    "model": result.model,
                    "token_usage": result.token_usage,
                    "error": result.error,
                },
            )
            await session.commit()

    return json.dumps(result.to_dict())


@activity.defn
async def reviewer_activity(
    worker_results_json: str,
    agent_run_id: str,
    retry_count: int,
) -> str:
    """Perform self-critique using deepseek-r1.

    Returns a JSON string of the review result.
    """
    import json

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.execution import reviewer_node
    from forge.audit import log_event
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun

    worker_results = json.loads(worker_results_json)

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, _parse_uuid(agent_run_id))

        state = await reviewer_node(
            {
                "agent_run_id": agent_run_id,
                "worker_results": worker_results,
                "retry_count": retry_count,
            },
            agent_run=agent_run,
            retry_count=retry_count,
        )

        review_result = state.get("review_result", {})

        # Log audit event
        if agent_run:
            await log_event(
                session,
                entity_type="agent_run",
                entity_id=agent_run.id,
                action="reviewer_critiqued",
                actor=f"agent:{settings.model_reviewer}",
                metadata={
                    "attempt": retry_count + 1,
                    "approve": review_result.get("approve", False),
                    "critique": review_result.get("critique", "")[:500],
                    "issues": review_result.get("issues", []),
                    "model": settings.model_reviewer,
                },
            )
            await session.commit()

        return json.dumps(review_result)


@activity.defn
async def produce_diff_activity(
    worker_results_json: str,
    agent_run_id: str,
    review_result_json: str,
    orchestrator_usage_json: str,
    repo_path: str,
) -> dict[str, Any]:
    """Produce the final unified diff and update the agent run.

    Accumulates token cost across all agent LLM calls (orchestrator +
    workers + reviewer) and stores it in agent_runs.cost.
    Fires the "executed" audit event on both success and failure paths.

    The diff is produced by applying each worker's diff sequentially to a
    sandbox copy of the repo and generating a single combined ``git diff``
    from the final file state (VAL-EXEC-010, VAL-CROSS-036).
    """
    import json
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.execution import (
        _is_trivial_diff,
        accumulate_run_cost,
        merge_worker_diffs,
    )
    from forge.audit import log_event
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun

    worker_results = json.loads(worker_results_json)
    review_result = json.loads(review_result_json) if review_result_json else None
    orchestrator_usage = json.loads(orchestrator_usage_json) if orchestrator_usage_json else None
    diff = merge_worker_diffs(worker_results, repo_path=repo_path)

    # Accumulate token cost across all agent LLM calls
    total_cost = accumulate_run_cost(worker_results, review_result, orchestrator_usage)

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, _parse_uuid(agent_run_id))
        if agent_run is None:
            raise ValueError(f"agent_run {agent_run_id} not found")

        if _is_trivial_diff(diff):
            agent_run.status = "failed"
            agent_run.completed_at = datetime.now(UTC)
            agent_run.diff = ""
            agent_run.cost = total_cost

            await log_event(
                session,
                entity_type="agent_run",
                entity_id=agent_run.id,
                action="failed",
                actor="system:reviewer",
                metadata={
                    "reason": "no_meaningful_changes",
                    "cost": str(total_cost),
                },
            )
            # Fire "executed" event on failure too
            await log_event(
                session,
                entity_type="agent_run",
                entity_id=agent_run.id,
                action="executed",
                actor="system",
                metadata={
                    "status": "failed",
                    "reason": "no_meaningful_changes",
                    "orchestrator_model": agent_run.orchestrator_model,
                    "worker_model": agent_run.worker_model,
                    "reviewer_model": agent_run.reviewer_model,
                    "cost": str(total_cost),
                },
            )
            await session.commit()

            return {"status": "failed", "diff": ""}

        agent_run.diff = diff
        agent_run.status = "success"
        agent_run.completed_at = datetime.now(UTC)
        agent_run.cost = total_cost

        await log_event(
            session,
            entity_type="agent_run",
            entity_id=agent_run.id,
            action="executed",
            actor="system",
            metadata={
                "status": "success",
                "diff_length": len(diff),
                "orchestrator_model": agent_run.orchestrator_model,
                "worker_model": agent_run.worker_model,
                "reviewer_model": agent_run.reviewer_model,
                "cost": str(total_cost),
            },
        )
        await session.commit()

        return {"status": "success", "diff": diff}


@activity.defn
async def finalize_activity(
    agent_run_id: str,
    status: str,
    error: str | None,
    worker_results_json: str,
    review_result_json: str,
    orchestrator_usage_json: str,
) -> dict[str, Any]:
    """Finalize the agent run — update status, compute cost, and log audit event.

    Fires the "executed" audit event on both success and failure paths.
    Accumulates token cost from all agent LLM calls.
    """
    import json
    from datetime import UTC, datetime

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.execution import accumulate_run_cost
    from forge.audit import log_event
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun

    worker_results = json.loads(worker_results_json) if worker_results_json else []
    review_result = json.loads(review_result_json) if review_result_json else None
    orchestrator_usage = json.loads(orchestrator_usage_json) if orchestrator_usage_json else None

    # Accumulate token cost across all agent LLM calls
    total_cost = accumulate_run_cost(worker_results, review_result, orchestrator_usage)

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, _parse_uuid(agent_run_id))
        if agent_run is None:
            raise ValueError(f"agent_run {agent_run_id} not found")

        agent_run.status = status
        if not agent_run.completed_at:
            agent_run.completed_at = datetime.now(UTC)
        agent_run.cost = total_cost

        if status == "failed":
            await log_event(
                session,
                entity_type="agent_run",
                entity_id=agent_run.id,
                action="failed",
                actor="system",
                metadata={
                    "reason": error or "unknown",
                    "cost": str(total_cost),
                },
            )
        # Fire "executed" event on both success and failure paths
        await log_event(
            session,
            entity_type="agent_run",
            entity_id=agent_run.id,
            action="executed",
            actor="system",
            metadata={
                "status": status,
                "reason": error or "unknown",
                "orchestrator_model": agent_run.orchestrator_model,
                "worker_model": agent_run.worker_model,
                "reviewer_model": agent_run.reviewer_model,
                "cost": str(total_cost),
            },
        )
        await session.commit()

        return {"status": status, "agent_run_id": agent_run_id}


# ---------------------------------------------------------------------------
# Workflow
# ---------------------------------------------------------------------------


@workflow.defn
class ExecutionWorkflow:
    """Temporal workflow for durable agent execution (VAL-EXEC-011).

    The workflow runs:
    1. Gitleaks pre-flight activity
    2. Orchestrator activity (decompose into sub-tasks)
    3. Worker activities in parallel (VAL-EXEC-020)
    4. Reviewer activity with retry loop (VAL-EXEC-009)
    5. Produce diff activity
    6. Finalize activity

    If the worker process crashes, the workflow resumes from the last
    completed activity.
    """

    @workflow.run
    async def run(
        self,
        work_order_id: str,
        repo_path: str,
        agent_run_id: str,
        actor: str = "system",
    ) -> dict[str, Any]:
        # 1. Gitleaks pre-flight
        gitleaks_result = await workflow.execute_activity(
            gitleaks_preflight_activity,
            args=[repo_path, agent_run_id],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        if gitleaks_result["status"] in ("blocked", "failed"):
            return gitleaks_result

        # 2. Orchestrator
        import json
        orchestrator_result_json = await workflow.execute_activity(
            orchestrator_activity,
            args=[work_order_id, agent_run_id],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )
        orchestrator_result = json.loads(orchestrator_result_json)
        sub_tasks = orchestrator_result.get("sub_tasks", [])
        orchestrator_usage = orchestrator_result.get("token_usage", {})

        if not sub_tasks:
            # No sub-tasks — fail
            await workflow.execute_activity(
                finalize_activity,
                args=[
                    agent_run_id,
                    "failed",
                    "No sub-tasks produced by orchestrator",
                    json.dumps([]),
                    json.dumps(None),
                    json.dumps(orchestrator_usage),
                ],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            return {"status": "failed", "error": "No sub-tasks produced"}

        # 3. Workers in parallel (VAL-EXEC-020, VAL-CROSS-034)
        worker_coros = [
            workflow.execute_activity(
                worker_activity,
                args=[json.dumps(st), repo_path, agent_run_id, 0, None],
                start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            for st in sub_tasks
        ]
        worker_results_json_list = await asyncio.gather(*worker_coros) if worker_coros else []
        worker_results = [json.loads(wr) for wr in worker_results_json_list]

        # 4. Reviewer with retry loop
        review_result = {"approve": False}
        for attempt in range(MAX_REVIEWER_RETRIES):
            review_json = await workflow.execute_activity(
                reviewer_activity,
                args=[json.dumps(worker_results), agent_run_id, attempt],
                start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            review_result = json.loads(review_json)

            if review_result.get("approve", False):
                break

            # Retry: re-run workers with critique (VAL-EXEC-009)
            if attempt + 1 < MAX_REVIEWER_RETRIES:
                critique = review_result.get("critique", "")
                retry_coros = [
                    workflow.execute_activity(
                        worker_activity,
                        args=[json.dumps(st), repo_path, agent_run_id, attempt + 1, critique],
                        start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
                        retry_policy=DEFAULT_RETRY_POLICY,
                    )
                    for st in sub_tasks
                ]
                retry_results = await asyncio.gather(*retry_coros) if retry_coros else []
                worker_results = [json.loads(wr) for wr in retry_results]

        # Check if reviewer still rejects
        if not review_result.get("approve", False):
            await workflow.execute_activity(
                finalize_activity,
                args=[
                    agent_run_id,
                    "failed",
                    "Reviewer rejected after max retries",
                    json.dumps(worker_results),
                    json.dumps(review_result),
                    json.dumps(orchestrator_usage),
                ],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY_POLICY,
            )
            return {"status": "failed", "error": "Reviewer rejected after max retries"}

        # 5. Produce diff
        diff_result = await workflow.execute_activity(
            produce_diff_activity,
            args=[
                json.dumps(worker_results),
                agent_run_id,
                json.dumps(review_result),
                json.dumps(orchestrator_usage),
                repo_path,
            ],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        # 6. Auto-trigger validation after successful agent run
        # VAL-VALIDATE-016: Validation runs automatically after success.
        # VAL-VALIDATE-025: Validation pipeline is durable via Temporal.
        if diff_result.get("status") == "success" and diff_result.get("diff"):
            try:
                # Fix #3: Compute feedback_depth from prior validation_results
                # for the same feature_node_id so the MAX_FEEDBACK_DEPTH=3
                # escalation branch (VAL-VALIDATE-021) is exercised instead
                # of dead code (was hard-coded to 0).
                feedback_depth = await workflow.execute_activity(
                    count_prior_validation_results_activity,
                    args=[work_order_id],
                    start_to_close_timeout=timedelta(seconds=15),
                    retry_policy=DEFAULT_RETRY_POLICY,
                )

                validation_result = await workflow.execute_child_workflow(
                    ValidationWorkflow.run,
                    args=[
                        agent_run_id,
                        work_order_id,
                        repo_path,
                        diff_result["diff"],
                        False,  # is_web_app
                        feedback_depth,  # populated from prior validation_results
                        json.dumps(review_result),
                        None,  # app_url
                    ],
                    id=f"forge-validation-{agent_run_id}",
                )
                logger.info("Validation completed: %s", validation_result)
            except Exception as e:
                logger.warning("Validation workflow failed: %s", e)

        return diff_result


# ---------------------------------------------------------------------------
# Client helper
# ---------------------------------------------------------------------------


async def start_execution_workflow(
    work_order_id: str,
    repo_path: str,
    agent_run_id: str,
    actor: str = "system",
) -> str:
    """Start a Temporal workflow for agent execution.

    Returns the Temporal workflow ID (VAL-EXEC-021).

    Raises:
        Exception: If Temporal is not available or the workflow cannot be started.
    """
    client = await Client.connect(settings.temporal_address)

    workflow_id = f"forge-execution-{agent_run_id}"

    await client.start_workflow(
        ExecutionWorkflow.run,
        args=[work_order_id, repo_path, agent_run_id, actor],
        id=workflow_id,
        task_queue="forge-execution",
    )

    return workflow_id


# ---------------------------------------------------------------------------
# M5: Validation pipeline activities (VAL-VALIDATE-025)
# ---------------------------------------------------------------------------


@activity.defn
async def count_prior_validation_results_activity(
    work_order_id: str,
) -> int:
    """Count prior validation_results for the same feature_node_id.

    Fix #3: Used to populate ``feedback_depth`` before auto-triggering the
    validation child workflow, so the MAX_FEEDBACK_DEPTH=3 escalation
    branch (VAL-VALIDATE-021) is exercised instead of dead code.
    """
    from uuid import UUID

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.validation import count_prior_validation_results
    from forge.db import get_session_factory
    from forge.models.work_order import WorkOrder

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        work_order = await session.get(WorkOrder, UUID(work_order_id))
        if work_order is None:
            return 0
        return await count_prior_validation_results(
            session, work_order.feature_node_id
        )


@activity.defn
async def apply_diff_activity(
    diff: str,
    repo_path: str,
) -> dict[str, Any]:
    """Apply agent diff to a clean checkout (VAL-VALIDATE-018).

    Returns the checkout path and whether application succeeded.
    """
    from forge.agents.validation import apply_diff_to_clean_checkout

    checkout_path, success, error = apply_diff_to_clean_checkout(diff, repo_path)
    return {
        "checkout_path": checkout_path,
        "success": success,
        "error": error,
    }


@activity.defn
async def run_tests_activity(checkout_path: str) -> str:
    """Run unit/integration tests (VAL-VALIDATE-001)."""
    import json as _json

    from forge.agents.validation import run_tests

    result = run_tests(checkout_path)
    return _json.dumps(result.to_dict())


@activity.defn
async def run_lint_activity(checkout_path: str, modified_files: list[str]) -> str:
    """Run lint + typecheck (VAL-VALIDATE-002)."""
    import json as _json

    from forge.agents.validation import run_lint_typecheck

    result = run_lint_typecheck(checkout_path, modified_files)
    return _json.dumps(result.to_dict())


@activity.defn
async def run_sast_activity(
    checkout_path: str,
    modified_files: list[str],
    review_result_json: str,
) -> str:
    """Run SAST scanners (VAL-VALIDATE-003/004/006).

    SAST is authoritative over the LLM reviewer for security.
    """
    import json as _json

    from forge.agents.validation import run_sast

    review_result = _json.loads(review_result_json) if review_result_json else None
    result = run_sast(checkout_path, modified_files, review_result)
    return _json.dumps(result.to_dict())


@activity.defn
async def run_qa_activity(
    checkout_path: str,
    is_web_app: bool,
    app_url: str | None,
) -> str:
    """Run Playwright QA (VAL-VALIDATE-007/008/028)."""
    import json as _json

    from forge.agents.validation import run_playwright_qa

    result = run_playwright_qa(checkout_path, is_web_app, app_url)
    return _json.dumps(result.to_dict())


@activity.defn
async def finalize_validation_activity(
    agent_run_id: str,
    work_order_id: str,
    test_results_json: str,
    lint_results_json: str,
    sast_results_json: str,
    qa_results_json: str,
    modified_files: list[str],
    repo_path: str,
    feedback_depth: int,
    review_result_json: str,
    is_web_app: bool,
) -> dict[str, Any]:
    """Finalize validation: determine pass/fail, create follow-up WO, persist results.

    VAL-VALIDATE-009 through VAL-VALIDATE-012: failures create follow-up WO.
    VAL-VALIDATE-015: all-pass = no follow-up.
    VAL-VALIDATE-021: feedback loop converges with max depth escalation.
    """
    import json as _json
    from uuid import UUID

    from sqlalchemy.ext.asyncio import create_async_engine

    from forge.agents.validation import (
        MAX_FEEDBACK_DEPTH,
        VALIDATOR_ACTOR,
        ValidationOutcome,
        create_follow_up_work_order,
    )
    from forge.audit import log_event
    from forge.db import get_session_factory
    from forge.models.agent_run import AgentRun
    from forge.models.validation_result import ValidationResult
    from forge.models.work_order import WorkOrder

    test_results = _json.loads(test_results_json)
    lint_results = _json.loads(lint_results_json)
    sast_results = _json.loads(sast_results_json)
    qa_results = _json.loads(qa_results_json)
    review_result = _json.loads(review_result_json) if review_result_json else None

    # Determine overall status
    overall_fail = (
        test_results.get("status") == "fail" or
        lint_results.get("status") == "fail" or
        sast_results.get("status") == "fail" or
        qa_results.get("status") == "fail"
    )
    overall_status = "fail" if overall_fail else "pass"

    engine = create_async_engine(settings.database_url)
    session_factory = get_session_factory(engine)

    async with session_factory() as session:
        agent_run = await session.get(AgentRun, UUID(agent_run_id))
        work_order = await session.get(WorkOrder, UUID(work_order_id))

        if agent_run is None or work_order is None:
            raise ValueError("agent_run or work_order not found")

        outcome = ValidationOutcome(
            status=overall_status,
            test_results=test_results,
            sast_results=sast_results,
            qa_findings=qa_results,
            scanned_files=modified_files,
            diff_applied=True,
            review_result=review_result,
        )

        follow_up_id = None

        if overall_status == "fail":
            if feedback_depth >= MAX_FEEDBACK_DEPTH:
                # Escalate (VAL-VALIDATE-021)
                outcome.escalated = True
                await log_event(
                    session,
                    entity_type="agent_run",
                    entity_id=agent_run.id,
                    action="escalated",
                    actor=VALIDATOR_ACTOR,
                    metadata={
                        "feedback_depth": feedback_depth,
                        "max_depth": MAX_FEEDBACK_DEPTH,
                        "reason": "Max feedback depth exceeded",
                        "feature_node_id": str(work_order.feature_node_id),
                    },
                )
            else:
                # Create follow-up WO (VAL-VALIDATE-009/010/011)
                if sast_results.get("status") == "fail":
                    follow_up = await create_follow_up_work_order(
                        session, work_order, outcome, "sast", sast_results.get("details", {})
                    )
                elif test_results.get("status") == "fail":
                    follow_up = await create_follow_up_work_order(
                        session, work_order, outcome, "test", test_results.get("details", {})
                    )
                elif lint_results.get("status") == "fail":
                    follow_up = await create_follow_up_work_order(
                        session, work_order, outcome, "lint", lint_results.get("details", {})
                    )
                elif qa_results.get("status") == "fail":
                    follow_up = await create_follow_up_work_order(
                        session, work_order, outcome, "qa", qa_results.get("details", {})
                    )
                else:
                    follow_up = None

                if follow_up:
                    follow_up_id = follow_up.id
                    outcome.follow_up_work_order_id = follow_up_id

        # Persist validation result
        vr = ValidationResult(
            agent_run_id=agent_run.id,
            test_results=test_results,
            sast_results=sast_results,
            qa_findings=qa_results,
            status=overall_status,
            follow_up_work_order_id=follow_up_id,
        )
        session.add(vr)
        await session.flush()

        await log_event(
            session,
            entity_type="validation_result",
            entity_id=vr.id,
            action="validated",
            actor=VALIDATOR_ACTOR,
            metadata={
                "agent_run_id": str(agent_run.id),
                "status": overall_status,
                "follow_up_work_order_id": str(follow_up_id) if follow_up_id else None,
                "feedback_depth": feedback_depth,
                "escalated": outcome.escalated,
                "test_status": test_results.get("status"),
                "sast_status": sast_results.get("status"),
                "qa_status": qa_results.get("status"),
            },
        )
        await session.commit()

        return {
            "status": overall_status,
            "validation_result_id": str(vr.id),
            "follow_up_work_order_id": str(follow_up_id) if follow_up_id else None,
            "escalated": outcome.escalated,
        }


@workflow.defn
class ValidationWorkflow:
    """Temporal workflow for durable validation (VAL-VALIDATE-025).

    The validation pipeline runs as a Temporal workflow so that if the
    Forge Worker crashes during validation, the pipeline resumes from
    the last completed activity.

    Workflow:
    1. Apply diff to clean checkout
    2. Run tests
    3. Run lint + typecheck
    4. Run SAST (Bandit + ESLint security)
    5. Run Playwright QA
    6. Finalize (determine pass/fail, create follow-up WO, persist)
    """

    @workflow.run
    async def run(
        self,
        agent_run_id: str,
        work_order_id: str,
        repo_path: str,
        diff: str,
        is_web_app: bool,
        feedback_depth: int,
        review_result_json: str,
        app_url: str | None = None,
    ) -> dict[str, Any]:
        import json

        # 1. Parse modified files from diff
        from forge.agents.validation import parse_modified_files

        # parse_modified_files is a pure function — safe to call in workflow
        modified_files = parse_modified_files(diff)

        # 2. Apply diff to clean checkout
        apply_result = await workflow.execute_activity(
            apply_diff_activity,
            args=[diff, repo_path],
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        if not apply_result["success"]:
            # Diff application failed — finalize as fail
            return await workflow.execute_activity(
                finalize_validation_activity,
                args=[
                    agent_run_id, work_order_id,
                    json.dumps({"status": "error", "error": apply_result.get("error")}),
                    json.dumps({"status": "skipped"}),
                    json.dumps({"status": "skipped", "findings": []}),
                    json.dumps({"status": "skipped"}),
                    modified_files, repo_path, feedback_depth,
                    review_result_json, is_web_app,
                ],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=DEFAULT_RETRY_POLICY,
            )

        checkout_path = apply_result["checkout_path"]

        # 3. Run tests, lint, SAST (can be parallel)
        test_coro = workflow.execute_activity(
            run_tests_activity,
            args=[checkout_path],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )
        lint_coro = workflow.execute_activity(
            run_lint_activity,
            args=[checkout_path, modified_files],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )
        sast_coro = workflow.execute_activity(
            run_sast_activity,
            args=[checkout_path, modified_files, review_result_json],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        test_json, lint_json, sast_json = await asyncio.gather(
            test_coro, lint_coro, sast_coro
        )

        # 4. Run QA (after tests, since QA may need the app running)
        qa_json = await workflow.execute_activity(
            run_qa_activity,
            args=[checkout_path, is_web_app, app_url],
            start_to_close_timeout=ACTIVITY_START_TO_CLOSE,
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        # 5. Finalize
        result = await workflow.execute_activity(
            finalize_validation_activity,
            args=[
                agent_run_id, work_order_id,
                test_json, lint_json, sast_json, qa_json,
                modified_files, repo_path, feedback_depth,
                review_result_json, is_web_app,
            ],
            start_to_close_timeout=timedelta(seconds=60),
            retry_policy=DEFAULT_RETRY_POLICY,
        )

        return result


async def start_validation_workflow(
    agent_run_id: str,
    work_order_id: str,
    repo_path: str,
    diff: str,
    is_web_app: bool = False,
    feedback_depth: int = 0,
    review_result_json: str = "null",
    app_url: str | None = None,
) -> str:
    """Start a Temporal validation workflow.

    Returns the Temporal workflow ID (VAL-VALIDATE-025).
    """
    client = await Client.connect(settings.temporal_address)

    workflow_id = f"forge-validation-{agent_run_id}"

    await client.start_workflow(
        ValidationWorkflow.run,
        args=[agent_run_id, work_order_id, repo_path, diff, is_web_app,
              feedback_depth, review_result_json, app_url],
        id=workflow_id,
        task_queue="forge-execution",
    )

    return workflow_id


# ---------------------------------------------------------------------------
# Utils
# ---------------------------------------------------------------------------


def _parse_uuid(uuid_str: str):
    """Parse a UUID string, handling both str and UUID types."""
    from uuid import UUID

    if isinstance(uuid_str, UUID):
        return uuid_str
    return UUID(uuid_str)
