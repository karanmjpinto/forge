"""Temporal worker process for durable agent execution (M4).

This process hosts the Temporal workflows and activities for the
Forge execution engine. It connects to the Temporal server on
localhost:7233 and polls the ``forge-execution`` task queue.

Run with: ``cd forge/backend && uv run python -m forge.temporal.worker``

The worker registers:
- ``ExecutionWorkflow`` — the main execution workflow (VAL-EXEC-011)
- All activity functions from ``forge.temporal.workflows``

If the worker crashes, Temporal preserves the workflow state. When a
new worker starts, it picks up the workflow and resumes from the last
completed activity (VAL-EXEC-011).
"""

from __future__ import annotations

import asyncio
import logging
import sys

from temporalio.client import Client
from temporalio.worker import Worker

from forge.config import settings
from forge.temporal.workflows import (
    ExecutionWorkflow,
    ValidationWorkflow,
    apply_diff_activity,
    count_prior_validation_results_activity,
    finalize_activity,
    finalize_validation_activity,
    gitleaks_preflight_activity,
    orchestrator_activity,
    produce_diff_activity,
    reviewer_activity,
    run_lint_activity,
    run_qa_activity,
    run_sast_activity,
    run_tests_activity,
    worker_activity,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Task queue for Forge execution workflows.
TASK_QUEUE = "forge-execution"


async def main() -> None:
    """Start the Temporal worker."""
    logger.info("Connecting to Temporal at %s", settings.temporal_address)
    client = await Client.connect(settings.temporal_address)

    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[ExecutionWorkflow, ValidationWorkflow],
        activities=[
            gitleaks_preflight_activity,
            orchestrator_activity,
            worker_activity,
            reviewer_activity,
            produce_diff_activity,
            finalize_activity,
            # M5 validation activities (VAL-VALIDATE-025)
            apply_diff_activity,
            run_tests_activity,
            run_lint_activity,
            run_sast_activity,
            run_qa_activity,
            finalize_validation_activity,
            # Feedback-depth computation (Fix #3, VAL-VALIDATE-021)
            count_prior_validation_results_activity,
        ],
    )

    logger.info("Starting Temporal worker on task queue '%s'", TASK_QUEUE)
    await worker.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Worker interrupted, shutting down")
        sys.exit(0)
