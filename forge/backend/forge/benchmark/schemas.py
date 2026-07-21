"""Pydantic v2 schemas for the Benchmark API (M8)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RunBenchmarkRequest(BaseModel):
    """POST /api/benchmark/run request body."""

    task_id: str = Field(
        ...,
        description=(
            "Benchmark task ID to run, e.g. 'task-1-crud-app'. "
            "Must match a task file in benchmark/tasks/."
        ),
    )
    actor: str = Field(
        default="benchmark-runner",
        min_length=1,
        description="Who triggered the run (for audit events).",
    )
    skip_llm: bool = Field(
        default=True,
        description=(
            "If True (default), run in deterministic mode using the "
            "task's pre-baked diff — no Ollama calls. If False, invoke "
            "the real LangGraph execution graph (slow, ~minutes per task)."
        ),
    )
    use_temporal: bool = Field(
        default=False,
        description=(
            "Whether to attempt Temporal workflow durability for the "
            "execution stage (only relevant when skip_llm=False)."
        ),
    )


class GenerateReportRequest(BaseModel):
    """POST /api/benchmark/report request body."""

    run_ids: list[UUID] | None = Field(
        default=None,
        description=(
            "Optional list of benchmark run IDs to include in the report. "
            "If omitted, the most recent run for each of the 3 tasks is used."
        ),
    )
    output_filename: str = Field(
        default="report.md",
        description="Filename (under benchmark/results/) for the report.",
    )


class BenchmarkRunResultOut(BaseModel):
    """Response schema for a single benchmark run result."""

    model_config = ConfigDict(from_attributes=True)

    run_id: UUID
    task_id: str
    task_name: str
    category: str
    status: str  # "success", "failed", "blocked"
    skip_llm: bool
    started_at: datetime
    completed_at: datetime | None = None
    wall_clock_time_seconds: float = 0.0
    total_token_cost: str = "0"
    human_interventions: int = 0
    intervention_log: list[dict[str, Any]] = Field(default_factory=list)
    # Entity IDs produced by each pipeline stage (VAL-BENCH-002):
    # each stage produces an entity ID queryable via the Forge API.
    entity_ids: dict[str, str] = Field(default_factory=dict)
    # Validation result summary (for code-quality section of the report).
    validation_status: str | None = None
    test_results: dict[str, Any] | None = None
    sast_results: dict[str, Any] | None = None
    qa_findings: dict[str, Any] | None = None
    # Agent run summary (for coordination-overhead section).
    agent_run_status: str | None = None
    agent_run_diff_lines: int = 0
    llm_call_count: int = 0
    sub_task_count: int = 0
    reviewer_iterations: int = 0
    coordination_time_seconds: float = 0.0
    execution_time_seconds: float = 0.0
    # Cost breakdown by role (VAL-BENCH-010).
    orchestrator_cost: str = "0"
    worker_cost: str = "0"
    reviewer_cost: str = "0"
    # Traceability + auditability summary.
    trace_chain_complete: bool = False
    audit_event_count: int = 0
    # Reproducibility helper: a deterministic salt used to derive the
    # run_id so two runs of the same task produce distinct but
    # comparable results (VAL-BENCH-012).
    reproducibility_salt: str = ""
    error: str | None = None


class BenchmarkRunListItem(BaseModel):
    """Compact list item for benchmark runs."""

    model_config = ConfigDict(from_attributes=True)

    run_id: UUID
    task_id: str
    task_name: str
    category: str
    status: str
    skip_llm: bool
    started_at: datetime
    completed_at: datetime | None = None
    wall_clock_time_seconds: float = 0.0
    total_token_cost: str = "0"
    human_interventions: int = 0


class GenerateReportResponse(BaseModel):
    """Response from POST /api/benchmark/report."""

    report_path: str = Field(..., description="Absolute path to the generated report file.")
    report_url: str = Field(..., description="URL path to fetch the report.")
    run_count: int = Field(..., description="Number of runs included in the report.")
    sections: list[str] = Field(
        ..., description="Section headings included in the report."
    )
    bytes_written: int = Field(..., description="Report file size in bytes.")
