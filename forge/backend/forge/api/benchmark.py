"""Benchmark API — M8 Comparator Benchmark endpoints.

Endpoints:
- POST   /api/benchmark/run          — execute a benchmark task end-to-end
- GET    /api/benchmark/results      — list benchmark run results
- GET    /api/benchmark/results/{id} — retrieve a single run result
- POST   /api/benchmark/report       — generate the comparison report
- GET    /api/benchmark/tasks        — list the 3 fixed task definitions
- GET    /api/benchmark/report-file  — serve the latest report file
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from forge.benchmark import list_tasks, run_benchmark_task
from forge.benchmark.persistence import (
    RESULTS_DIR,
    list_runs,
    load_run,
)
from forge.benchmark.report import REPORT_SECTIONS, generate_comparison_report
from forge.benchmark.schemas import (
    BenchmarkRunListItem,
    BenchmarkRunResultOut,
    GenerateReportRequest,
    GenerateReportResponse,
    RunBenchmarkRequest,
)
from forge.db import get_session

router = APIRouter(prefix="/api/benchmark", tags=["benchmark"])


# ---------------------------------------------------------------------------
# GET /api/benchmark/tasks — list the 3 fixed task definitions (VAL-BENCH-001)
# ---------------------------------------------------------------------------


@router.get(
    "/tasks",
    response_model=list[dict],
    summary="List the 3 fixed benchmark task definitions (VAL-BENCH-001)",
)
async def list_benchmark_tasks() -> list[dict]:
    """Return the 3 fixed benchmark task definitions.

    Each task definition contains: task_id, name, category, description,
    PRD, target_repo, expected_output, and success_validation. The 3
    categories are crud_app, feature_addition, bugfix_regression
    (VAL-BENCH-001).
    """
    return [
        {
            "task_id": t.task_id,
            "name": t.name,
            "category": t.category,
            "description": t.description,
            "target_repo": t.target_repo,
            "is_web_app": t.is_web_app,
            "expected_output": t.expected_output,
            "success_validation": t.success_validation,
        }
        for t in list_tasks()
    ]


# ---------------------------------------------------------------------------
# POST /api/benchmark/run — execute a benchmark task (VAL-BENCH-002)
# ---------------------------------------------------------------------------


@router.post(
    "/run",
    response_model=BenchmarkRunResultOut,
    status_code=status.HTTP_201_CREATED,
    summary="Execute a benchmark task end-to-end through the Forge pipeline",
)
async def run_benchmark(
    payload: RunBenchmarkRequest,
    session: AsyncSession = Depends(get_session),
) -> BenchmarkRunResultOut:
    """Execute a benchmark task end-to-end.

    The runner exercises every pipeline stage (Requirement → FeatureNode
    → WorkOrder → AgentRun → ValidationResult) and records metrics:
    wall-clock time, token cost, human interventions
    (VAL-BENCH-002/003/004/005).

    In deterministic mode (``skip_llm=True``, default) the pre-baked
    diff is applied so the pipeline runs without Ollama. In live mode
    (``skip_llm=False``) the real LangGraph execution graph is invoked.
    """
    result = await run_benchmark_task(
        session,
        payload.task_id,
        actor=payload.actor,
        skip_llm=payload.skip_llm,
        use_temporal=payload.use_temporal,
    )
    return BenchmarkRunResultOut(
        run_id=result.run_id,
        task_id=result.task_id,
        task_name=result.task_name,
        category=result.category,
        status=result.status,
        skip_llm=result.skip_llm,
        started_at=result.started_at,
        completed_at=result.completed_at,
        wall_clock_time_seconds=result.metrics.wall_clock_time_seconds,
        total_token_cost=str(result.metrics.total_token_cost),
        human_interventions=result.metrics.human_interventions,
        intervention_log=[i.to_dict() for i in result.metrics.intervention_log],
        entity_ids=result.entity_ids,
        validation_status=result.validation_status,
        test_results=result.test_results,
        sast_results=result.sast_results,
        qa_findings=result.qa_findings,
        agent_run_status=result.agent_run_status,
        agent_run_diff_lines=result.agent_run_diff_lines,
        llm_call_count=result.metrics.llm_call_count,
        sub_task_count=result.metrics.sub_task_count,
        reviewer_iterations=result.metrics.reviewer_iterations,
        coordination_time_seconds=result.metrics.coordination_time_seconds,
        execution_time_seconds=result.metrics.execution_time_seconds,
        orchestrator_cost=str(result.metrics.orchestrator_cost),
        worker_cost=str(result.metrics.worker_cost),
        reviewer_cost=str(result.metrics.reviewer_cost),
        trace_chain_complete=result.trace_chain_complete,
        audit_event_count=result.audit_event_count,
        reproducibility_salt=result.reproducibility_salt,
        error=result.error,
    )


# ---------------------------------------------------------------------------
# GET /api/benchmark/results — list run results
# ---------------------------------------------------------------------------


@router.get(
    "/results",
    response_model=list[BenchmarkRunListItem],
    summary="List benchmark run results (optionally filtered by task_id)",
)
async def list_benchmark_results(
    task_id: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """List all benchmark run results, newest first."""
    runs = await list_runs(session, task_id=task_id)
    return [
        {
            "run_id": r["run_id"],
            "task_id": r["task_id"],
            "task_name": r["task_name"],
            "category": r["category"],
            "status": r["status"],
            "skip_llm": r["skip_llm"],
            "started_at": r["started_at"],
            "completed_at": r["completed_at"],
            "wall_clock_time_seconds": r["wall_clock_time_seconds"],
            "total_token_cost": r["total_token_cost"],
            "human_interventions": r["human_interventions"],
        }
        for r in runs
    ]


# ---------------------------------------------------------------------------
# GET /api/benchmark/results/{run_id} — retrieve a single run result
# ---------------------------------------------------------------------------


@router.get(
    "/results/{run_id}",
    response_model=BenchmarkRunResultOut,
    summary="Retrieve a single benchmark run result",
)
async def get_benchmark_result(
    run_id: UUID,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Return the full benchmark run result including metrics, entity IDs,
    validation summary, and traceability info."""
    result = await load_run(session, run_id)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"benchmark run {run_id} not found",
        )
    return result


# ---------------------------------------------------------------------------
# POST /api/benchmark/report — generate the comparison report (VAL-BENCH-006..011)
# ---------------------------------------------------------------------------


@router.post(
    "/report",
    response_model=GenerateReportResponse,
    status_code=status.HTTP_200_OK,
    summary="Generate the comparison report (VAL-BENCH-006 through VAL-BENCH-011)",
)
async def generate_report(
    payload: GenerateReportRequest,
    session: AsyncSession = Depends(get_session),
) -> GenerateReportResponse:
    """Generate the comparison report covering the five required
    dimensions (traceability, code quality, coordination overhead,
    auditability, cost) and write it to ``benchmark/results/``.

    If ``run_ids`` is omitted, the most recent run for each of the 3
    tasks is used.
    """
    if payload.run_ids:
        runs: list[dict] = []
        for rid in payload.run_ids:
            r = await load_run(session, rid)
            if r is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"benchmark run {rid} not found",
                )
            runs.append(r)
    else:
        # Use the most recent run for each task.
        all_runs = await list_runs(session)
        latest_by_task: dict[str, dict] = {}
        for r in all_runs:
            tid = r.get("task_id")
            if tid and tid not in latest_by_task:
                latest_by_task[tid] = r
        runs = list(latest_by_task.values())

    if not runs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "No benchmark runs found. Run POST /api/benchmark/run for "
                "each task first."
            ),
        )

    output_path = RESULTS_DIR / payload.output_filename
    written = generate_comparison_report(runs, output_path=output_path)

    return GenerateReportResponse(
        report_path=str(written),
        report_url=f"/api/benchmark/report-file?filename={payload.output_filename}",
        run_count=len(runs),
        sections=list(REPORT_SECTIONS),
        bytes_written=written.stat().st_size,
    )


# ---------------------------------------------------------------------------
# GET /api/benchmark/report-file — serve the latest report file
# ---------------------------------------------------------------------------


@router.get(
    "/report-file",
    summary="Download the generated benchmark report file",
)
async def download_report_file(filename: str = "report.md") -> FileResponse:
    """Serve the generated benchmark report file from
    ``benchmark/results/`` (VAL-BENCH-011)."""
    path = RESULTS_DIR / filename
    if not path.exists() or not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"report file '{filename}' not found in {RESULTS_DIR}",
        )
    return FileResponse(
        path=str(path),
        media_type="text/markdown",
        filename=filename,
    )
